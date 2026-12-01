import unittest
from hud_tony_scene import scene_data

class SceneTests(unittest.TestCase):
    def test_old_and_new_packets(self):
        a=scene_data({'eof':99_800_000_000,'objects':[['car',12,0],['van',17,1,.5],['car',999,0]]},
                     {'stamp':99.5,'bootEof':199_500_000_000,'cells':[[12,.5,2]]},100,200)
        self.assertEqual(len(a['objects']),2)
        self.assertEqual(a['cells'],[[12,.5,2]])
        self.assertIsNone(scene_data({'eof':98_000_000_000},{},100,200))
    def test_boot_stale(self):
        self.assertIsNone(scene_data({'eof':99_900_000_000,'bootEof':198_000_000_000},{},100,200))
    def test_invalid(self):
        self.assertEqual(scene_data({'eof':99_900_000_000,'objects':[[[],1,2],['car',12,float('nan')]]},{},100,200)['objects'],[])
    def test_oversized_json_integer(self):
        huge = 10**400
        self.assertIsNone(scene_data({'eof':huge},{},100,200))
        self.assertEqual(scene_data({'eof':99_900_000_000,'objects':[['car',huge,0],['car',12,0]]},{},100,200)['objects'],[['car',12,0,None]])
if __name__=='__main__':
    unittest.main()
