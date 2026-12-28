import unittest
from unittest.mock import patch

from openpilot.selfdrive.ui.offroad_pairing import pairing_client, pairing_hint, pairing_text


class Params(dict):
  def get_bool(self, key):
    return bool(self.get(key, False))


class TestOffroadPairing(unittest.TestCase):
  @patch("openpilot.selfdrive.ui.discord_pairing.requests.post")
  @patch("openpilot.selfdrive.ui.discord_pairing.threading.Thread")
  def test_session_switch_blocks_dialog_and_worker(self, worker, post):
    for name in ("IsOnroad", "ForceOffroad", "ForceOffroadActive", "ForceOffroadObserver"):
      params = Params(DongleId="abcdef0123456789", IsOffroad=True)
      pairing = pairing_client(params, lambda: True)
      self.assertTrue(pairing.enabled())
      params[name] = True
      self.assertFalse(pairing.enabled())
      pairing.submit("000123")
      pairing._send("000123", params["DongleId"])
    self.assertFalse(pairing_client({}, lambda: True).enabled())
    self.assertFalse(pairing_client(Params(), lambda: True).enabled())
    self.assertFalse(pairing_client(Params(IsOffroad=True), lambda: False).enabled())
    worker.assert_not_called()
    post.assert_not_called()

  @patch("openpilot.selfdrive.ui.discord_pairing.threading.Thread")
  def test_byte_params_and_invalid_identity(self, worker):
    params = Params(DongleId=b" ABCDEF0123456789 ", IsOffroad=True)
    pairing_client(params, lambda: True).submit("000123")
    self.assertEqual(worker.call_args.kwargs["args"], ("000123", "abcdef0123456789"))
    worker.reset_mock()
    params.update(DongleId=None, HardwareSerial=b"bad\xffserial")
    pairing_client(params, lambda: True).submit("000123")
    worker.assert_not_called()
    params.update(HardwareSerial=b"serial001")
    pairing_client(params, lambda: True).submit("000123")
    code, identity = worker.call_args.kwargs["args"]
    self.assertEqual(code, "000123")
    self.assertRegex(identity, "^clone-[0-9a-f]{24}$")
    self.assertNotIn("serial001", identity)

  def test_disclose_recipient(self):
    for locale in ("zh-CHT", "en-US", "ko-KR"):
      self.assertIn("g4nas.my", pairing_hint(locale))
    self.assertEqual(pairing_text("검토 대기", "zh-CHT"), "待審核")
    self.assertEqual(pairing_text("검토 대기", "en-US"), "Pending")
