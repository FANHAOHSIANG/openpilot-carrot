"""Only use an independently prepared, exact model on an identified app peer."""
from openpilot.common.jetlink_peer import may_provision
from openpilot.selfdrive.modeld.jetlink.contracts import validate_model_spec
from openpilot.selfdrive.modeld.jetlink.mac import PreparationDeferred
from jetlink.spec import ModelSpec


def use_resident(client, peer, pin, mode):
  spec = validate_model_spec(ModelSpec.from_dict(pin))
  if peer.get('protocol') != 3 or not may_provision(peer, mode):
    raise PreparationDeferred('Cinque Terre V3 requires a supported JetLink app')
  if peer.get('loaded') != spec.sha256:
    raise PreparationDeferred('With ignition off, prepare and select Cinque Terre V3 in the JetLink app')
  state = client.state()
  if not isinstance(state, dict) or state.get('loaded') != spec.sha256:
    raise PreparationDeferred('With ignition off, prepare and select Cinque Terre V3 in the JetLink app')
  try:
    actual = client.ensure_engine(spec.sha256, 0, frame_skip=spec.frame_skip, build_timeout=5)
    if actual.to_dict() != spec.to_dict():
      raise ValueError('Cinque Terre V3 JetLink model identity or contract mismatch')
    return actual
  except Exception:
    client.spec = None
    raise
