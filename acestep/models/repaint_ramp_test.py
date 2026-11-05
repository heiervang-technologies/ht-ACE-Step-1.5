"""Tests for the soft-seam repaint ramp shared by every DiT variant.

Model files are copied verbatim into checkpoint dirs and cannot import each
other, so each one carries its own ``_repaint_frame_cutoffs``. These tests pull
the helper out of every file by AST (no model/transformers import needed),
check the copies are identical, and check the ramp itself.
"""

import ast
import pathlib
import unittest

import torch

MODELS_DIR = pathlib.Path(__file__).parent
HELPER = "_repaint_frame_cutoffs"


def _model_files():
    return sorted(
        p for p in MODELS_DIR.glob("*/modeling_acestep_v15_*.py")
        if "def _repaint_step_injection" in p.read_text()
    )


def _load_helper(path):
    tree = ast.parse(path.read_text())
    src = {
        node.name: ast.get_source_segment(path.read_text(), node)
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in (HELPER, "_repaint_step_injection")
    }
    ns = {"torch": torch}
    for code in src.values():
        exec(code, ns)
    return ns[HELPER], ns["_repaint_step_injection"], src[HELPER]


class RepaintRampTest(unittest.TestCase):
    def setUp(self):
        self.files = _model_files()
        self.assertGreaterEqual(len(self.files), 6)
        self.cutoffs, self.inject, _ = _load_helper(self.files[0])

    def test_all_model_copies_identical(self):
        sources = {_load_helper(p)[2] for p in self.files}
        self.assertEqual(len(sources), 1, [str(p) for p in self.files])

    def test_ramp_zero_matches_hard_mask(self):
        mask = torch.tensor([[False] * 5 + [True] * 10])
        cut = self.cutoffs(mask, 8, 0)
        self.assertTrue(torch.equal(cut, torch.tensor([[8.0] * 5 + [0.0] * 10])))

    def test_ramp_is_monotonic_and_bounded(self):
        mask = torch.tensor([[False] * 5 + [True] * 20])
        cut = self.cutoffs(mask, 8, 10)[0]
        self.assertTrue(torch.all(cut[:5] == 8))
        ramp = cut[5:15]
        self.assertTrue(torch.all(ramp[1:] <= ramp[:-1]))
        self.assertTrue(torch.all((ramp > 0) & (ramp < 8)))
        self.assertTrue(torch.all(cut[15:] == 0))

    def test_ramp_stops_at_span_end(self):
        mask = torch.tensor([[False] * 3 + [True] * 4 + [False] * 3])
        cut = self.cutoffs(mask, 8, 10)[0]
        self.assertTrue(torch.all(cut[7:] == 8))
        self.assertTrue(torch.all(cut[3:7] < 8))

    def test_injection_follows_cutoffs_per_step(self):
        mask = torch.tensor([[False] * 2 + [True] * 6])
        cut = self.cutoffs(mask, 4, 4)
        xt = torch.zeros(1, 8, 1)
        src = torch.ones(1, 8, 1)
        noise = torch.zeros(1, 8, 1)
        injected_counts = torch.zeros(8)
        for step in range(4):
            out = self.inject(xt, src, ~(cut > step), 0.0, noise)
            injected_counts += out[0, :, 0]
        # held frames every step, ramp frames fewer and fewer, tail never
        self.assertEqual(injected_counts[:2].tolist(), [4.0, 4.0])
        ramp = injected_counts[2:6]
        self.assertTrue(torch.all(ramp[1:] <= ramp[:-1]))
        self.assertGreater(ramp[0].item(), ramp[-1].item())
        self.assertEqual(injected_counts[6:].tolist(), [0.0, 0.0])


if __name__ == "__main__":
    unittest.main()
