//! Read only length-framed cereal events from standard input.
//! No publication endpoints, vehicle interfaces, parameter writes or network I/O.
use std::{io::{self,Read},collections::{HashMap,BTreeSet},path::Path};
use openpilot_plannerd as pl;
use openpilot_controlsd as co;
use openpilot_locationd as loc;
use openpilot_messaging::state::{State,Options,Poll};
use openpilot_control_policy::numerics::Numerics;
use sha2::{Sha256,Digest};
type ResultX<T> = Result<T,Box<dyn std::error::Error>>;
#[derive(Clone,Default)]
struct Params(HashMap<String,String>, BTreeSet<String>);
impl Params {
 fn read(&mut self,k:&str)->String {
   if let Some(v)=self.0.get(k) {return v.clone()}
   self.1.insert(k.into());String::new()
 }
}
impl co::parameters::Parameters for Params {
 fn integer(&mut self,k:&'static str)->Result<i32,co::Error>{Ok(self.read(k).parse().unwrap_or(0))}
 fn boolean(&mut self,k:&'static str)->Result<bool,co::Error>{Ok(self.read(k)=="1")}
 fn float(&mut self,k:&'static str)->Result<f64,co::Error>{Ok(self.read(k).parse().unwrap_or(0.))}
 fn string(&mut self,k:&'static str)->Result<Option<String>,co::Error>{let v=self.read(k);Ok((!v.is_empty()).then_some(v))}
 fn put_integer(&mut self,k:&'static str,v:i32)->Result<(),co::Error>{self.0.insert(k.into(),v.to_string());Ok(())}
 fn put_boolean(&mut self,k:&'static str,v:bool)->Result<(),co::Error>{self.0.insert(k.into(),i32::from(v).to_string());Ok(())}
}
impl pl::parameters::Parameters for Params {
 fn integer(&mut self,k:&'static str)->Result<i32,pl::Error>{Ok(self.read(k).parse().unwrap_or(0))}
 fn float(&mut self,k:&'static str)->Result<f64,pl::Error>{Ok(self.read(k).parse().unwrap_or(0.))}
}
struct Time(f64);
impl pl::platform::Clock for Time{
 fn monotonic(&self)->f64{self.0}
 fn wall(&self)->f64{self.0}
 fn thread_cpu(&self)->f64{0.}
}
#[derive(Default)]
struct Sink(u64,usize,usize);
impl pl::runtime::Output for Sink {
 fn warning(&mut self,_:String)->Result<(),pl::Error>{self.1+=1;Ok(())}
 fn info(&mut self,_:String)->Result<(),pl::Error>{Ok(())}
 fn send(&mut self,name:&'static str,mut bytes:&[u8])->Result<(),pl::Error>{
  use openpilot_cereal::log_capnp::event;
  let msg=capnp::serialize::read_message(&mut bytes,Default::default())?;
  let e=msg.get_root::<event::Reader<'_>>()?;
  let v=e.get_valid() as u8;
  match e.which()?{
   event::LongitudinalPlan(a)=>{let a=a?;println!("G {} {} {} {} {}",self.0,v,a.get_model_mono_time(),a.get_a_target(),a.get_should_stop() as u8);}
   event::LateralPlan(a)=>{let a=a?;let c=a.get_curvatures()?;let cur=if c.is_empty(){f32::NAN}else{c.get(0)};println!("L {} {} {} {} {} {}",self.0,v,a.get_model_mono_time(),cur,a.get_mpc_solution_valid() as u8,a.get_lane_width());}
   _=>{let _=name;}
  }
  self.2+=1; Ok(())
 }
}
fn startup(cp:&[u8],p:&mut Params)->ResultX<co::controller::Controls>{
 let config=co::config::Config::decode(cp)?;
 let num=Numerics::load(Path::new("blas"))?;
 let iface=co::interface::ControlInterface::new(&config,p,Path::new("."),num)?;
 Ok(co::controller::Controls::new(config,iface,p)?)
}
fn control(c:&mut co::controller::Controls,p:&mut Params,s:&State,ns:u64)->ResultX<()>{
 let i=co::input_decode::decode(s,ns as f64*1e-9)?;
 let a=c.control(&i,p)?;
 println!("C {} {} {} {} {} {} {}",ns,a.lateral as u8,a.longitudinal as u8,a.torque,a.accel,a.curvature,a.errors.len());
 Ok(())
}
fn take(r:&mut dyn Read,len:usize)->io::Result<Vec<u8>>{
 if len>32*1024*1024{return Err(io::ErrorKind::InvalidData.into());}
 let mut buf=vec![0;len];r.read_exact(&mut buf)?;Ok(buf)
}
// A subscriber reads at most one (the newest) sample per topic per tick.
// Keep all IMU and CAN frames, which are separate non-conflated streams.
fn queue(q:&mut Vec<Vec<u8>>, keys:&mut Vec<String>, k:&str,b:Vec<u8>){
 if let Some(i)=keys.iter().position(|x| x==k){q[i]=b;}else{q.push(b);keys.push(k.to_string());}
}
fn main()->ResultX<()> {
 let (mut lk,mut pk,mut ck)=(vec![],vec![],vec![]);
 let mut r=io::BufReader::new(io::stdin().lock());
 let mut loc=loc::loop_state::LoopState::new(false,false)?;
 let locnames=["carState","liveCalibration","cameraOdometry"];
 let opt=|k:&str|Options{poll:Poll::One(k.into()),..Default::default()};
 let mut ls=State::new(&locnames,opt("cameraOdometry"))?;
 let mut cs=State::new(&co::SERVICES,opt("selfdriveState"))?;
 let mut ps=None;let mut lp=None;
 let mut ctrl=None;let mut pc=Params::default();let mut pp=Params::default();
 let (mut acc,mut gyr,mut lm,mut cm,mut pm)=(vec![],vec![],vec![],vec![],vec![]);
 let mut sink=Sink::default();
 let mut hasher=Sha256::new();let mut frames=0usize;let mut errors=[0usize;4];let mut init=false;
 loop {
  let mut head=[0;13]; r.read_exact(&mut head)?;
  let ns=u64::from_le_bytes(head[0..8].try_into()?);
  let t=ns as f64*1e-9;
  let name=String::from_utf8(take(&mut r,head[8] as usize)?)?;
  let b=take(&mut r,u32::from_le_bytes(head[9..13].try_into()?) as usize)?;
  let k=name.as_str();
  match k {
   "stop"=>break,
   "boundary"=>{println!("D {} {:x} {} {} {} {} {} {} {} {}",frames,hasher.finalize_reset(),errors[0],errors[1],errors[2],errors[3],sink.1,loc.initialized as u8,pc.1.len(),pp.1.len());frames=0;errors=[0;4];sink.1=0;continue;}
   "params"=>{pc.0=serde_json::from_slice(&b)?;pp=pc.clone();continue;}
   "seed"=>{if let Ok(seed)=loc::wire::seed(&b){loc.estimator.kf.reset(None,&seed.x,&seed.covariance)?;println!("seed applied");}continue;}
   "config"=>{
    if !init{
     init=true;
     match startup(&b,&mut pc){Ok(c)=>ctrl=Some(c),Err(e)=>eprintln!("control init {e}")}
     match pl::config::Config::decode(&b).and_then(|cfg|pl::runtime::Planner::load(cfg,Path::new("mpc"),&mut pp)){
      Ok(planner)=>{ps=Some(State::new(&pl::runtime::SERVICES,planner.options())?);lp=Some(planner)},
      Err(e)=>eprintln!("planning init {e}")
     }
    }
    continue;
   }
   "can"=>{
    match openpilot_card::can_wire::decode(&b){
     Ok(packet)=>{
      hasher.update(packet.mono_time.to_le_bytes());hasher.update((packet.frames.len() as u32).to_le_bytes());
      frames+=packet.frames.len();
      for a in packet.frames{hasher.update(a.address.to_le_bytes());hasher.update([a.bus,a.data.len() as u8]);hasher.update(&a.data);}
     }
     Err(_)=>errors[0]+=1,
    }
    continue;
   }
   "accelerometer"|"gyroscope"=>{
    match loc::wire::decode(&b){Ok(e)=>if k=="gyroscope"{gyr.push(e)}else{acc.push(e)},Err(_)=>errors[1]+=1}
    continue;
   }
   _=>{}
  }
  if locnames.contains(&k){queue(&mut lm,&mut lk,k,b.clone());}
  if co::SERVICES.contains(&k)&&ctrl.is_some(){queue(&mut cm,&mut ck,k,b.clone());}
  if pl::runtime::SERVICES.contains(&k)&&lp.is_some(){queue(&mut pm,&mut pk,k,b);}
  if k=="cameraOdometry"{
   ls.update(t,&lm)?;lm.clear();lk.clear();
   match loc.step(&ls,&acc,&gyr,||t){
    Ok(Some(o))=>{let a=o.pose;println!("P {} {} {} {} {}",ns,(a.filter_valid&&a.inputs_valid&&a.posenet_valid&&a.sensors_valid) as u8,a.x[3],a.x[8],a.timestamp);}
    Err(e)=>{if errors[1]==0{eprintln!("pose {e}")}errors[1]+=1;},
    _=>{}
   }
   acc.clear();gyr.clear();
  }
  if k=="modelV2"{
   if let (Some(p),Some(s))=(&mut lp,&mut ps){
    s.update(t,&pm)?;pm.clear();pk.clear();sink.0=ns;
    if let Err(e)=p.process(s,&mut pp,&Time(t),&mut sink){if errors[2]==0{eprintln!("plan {e}")}errors[2]+=1;}
   }
  }
  if k=="selfdriveState"{
   if let Some(c)=&mut ctrl {
    cs.update(t,&cm)?;cm.clear();ck.clear();
    if let Err(e)=control(c,&mut pc,&cs,ns){if errors[3]==0{eprintln!("ctrl {e}")}errors[3]+=1;}
   }
  }
 }
 Ok(())
}
