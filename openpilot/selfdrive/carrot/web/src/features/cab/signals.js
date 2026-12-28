// Indicators and blind spots at the edges of the screen. The device and the car stay the ones that warn.
/** {left, right: {lamp, near}, text}. Without fresh data nothing is shown. */
export function sideView(car,on=true){
  const side=(lamp,near)=>({lamp:car?.[lamp]===true,near:on&&car?.[near]===true}),left=side('leftBlinker','leftBlindspot'),right=side('rightBlinker','rightBlindspot');
  const hazard=left.lamp&&right.lamp;
  return {left,right,text:hazard?'':left.lamp&&left.near?'左側有車':right.lamp&&right.near?'右側有車':''};
}

// 1221 owns all indicator commands. This panel only mirrors fresh carState.
export function createSignalKeys({keys,readCar}){
  let open=false;
  for(const key of keys)key.disabled=true;
  function tick(){
    if(!open)return;
    const sides=sideView(readCar());
    for(const key of keys)key.setAttribute('aria-pressed',String(sides[key.dataset.side].lamp));
  }
  return {open(){open=true;tick();},close(){open=false;},tick};
}
