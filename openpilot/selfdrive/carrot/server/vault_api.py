"""Only the directly attached USB host may stage a transport change."""
import asyncio
import ipaddress
from aiohttp import web
from openpilot.common import vault_link


def usb_only(request):
  try:
    peer = request.transport.get_extra_info('peername')[0]
    local = request.transport.get_extra_info('sockname')[0]
    return local == '192.168.60.1' and ipaddress.ip_address(peer) in ipaddress.ip_network('192.168.60.0/24') and peer != local
  except (AttributeError, IndexError, TypeError, ValueError):
    return False


def register(app):
  mutex = asyncio.Lock()

  async def endpoint(request):
    if not usb_only(request):
      raise web.HTTPForbidden()
    if request.method == 'POST':
      mode = request.headers.get('X-C4-Vault-Mode')
      if mode not in vault_link.MODES or 'Origin' in request.headers or request.host != '192.168.60.1:7000':
        raise web.HTTPForbidden()
      if mutex.locked():
        raise web.HTTPConflict()
      async with mutex:
        from openpilot.common.forced_offroad import get_service
        get_service().status()
        if not await asyncio.to_thread(vault_link.can_stage):
          raise web.HTTPConflict()
        state = get_service().status()
        if not state["can_toggle"] or state["active"]:
          raise web.HTTPConflict()
        await asyncio.to_thread(vault_link.stage, mode)
    return web.json_response(vault_link.status(), headers={'Cache-Control': 'no-store'})

  app.router.add_get('/api/vault/transport', endpoint, allow_head=False)
  app.router.add_post('/api/vault/transport', endpoint)
