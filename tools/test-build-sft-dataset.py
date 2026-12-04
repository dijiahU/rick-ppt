"""Regression tests for verified dataset image materialization and run-relative rewrites."""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('build_sft_dataset', Path(__file__).with_name('build-sft-dataset.py'))
dataset = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dataset)


class Materialization(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'runs'
        self.run = self.root / 'task' / 'run'
        self.run.mkdir(parents=True)
        (self.run / 'manifest.json').write_text('{"status":"complete"}')
        self.source = self.run / 'sample.png'
        self.source.write_bytes(b'original image')
        self.digest = sha256(self.source.read_bytes()).hexdigest()
        self.out = Path(temp.name) / 'dataset'
        self.target = self.out / 'img' / self.digest[:2] / (self.digest+'.png')
        self.images = [{'ref':i, 'path':'sample.png', 'sha256':self.digest} for i in (0,1)]
        turns = [{'role':role, 'trainable':False, 'content':[{'type':'image','ref':i}]}
                 for i,role in enumerate(('user','tool'))]
        self.episode = {'images':self.images, 'episode_id':'pilot', 'turns':turns, 'meta':{
            'stats':{'trainable_turns':1,'images':2,'assistant_chars':1}, 'source':{
                'task_id':'task','run_id':'run','model':'m','status':'complete'},
            'gaps':[],'system_prompt_available':False}}

    def build(self):
        with patch.object(dataset, 'build_episode', return_value=(deepcopy(self.episode), None)):
            return dataset.main(['--trajectory-root',str(self.root),'--out',str(self.out),'--materialize',
                                 '--rewrite-run','--min-trainable-turns','1'])

    def test_idempotent_publish_and_rewrite(self):
        for _ in range(2):
            self.assertEqual(self.build(), 0)
            archived = json.loads((self.run/'episode.json').read_bytes())
            materialized = json.loads((self.out/'episodes/pilot.json').read_bytes())
            self.assertEqual(archived, self.episode)
            self.assertEqual(materialized['turns'], self.episode['turns'])
            self.assertEqual([s['path'] for s in materialized['images']], [str(self.target.relative_to(self.out))]*2)
            self.assertEqual(self.target.read_bytes(), self.source.read_bytes())

    def test_preserve_existing_corruption_and_previous_run(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'pre-existing invalid bytes')
        old = self.run/'episode.json'
        old.write_bytes(b'historical episode')
        self.assertNotEqual(self.build(), 0)
        self.assertEqual(self.target.read_bytes(), b'pre-existing invalid bytes')
        self.assertEqual(old.read_bytes(), b'historical episode')
        self.assertFalse((self.out/'episodes/pilot.json').exists())

    def test_missing_and_false_sources_fail_even_on_duplicate(self):
        self.assertEqual(self.build(), 0)
        linked = {self.digest: str(self.target.relative_to(self.out))}
        for relative in ('absent.png','different.png'):
            if relative=='different.png':
                (self.run/relative).write_bytes(b'incorrect source')
            sample = {'images':[dict(self.images[0],path=relative)]}
            with self.assertRaises(ValueError):
                dataset._materialize(sample,self.run,self.out,linked)

    def test_destination_without_hardlinks(self):
        with patch.object(dataset.os, 'link', side_effect=OSError('unsupported')):
            self.assertEqual(self.build(), 0)
            self.assertEqual(self.target.read_bytes(), self.source.read_bytes())


if __name__=='__main__':
    unittest.main()
