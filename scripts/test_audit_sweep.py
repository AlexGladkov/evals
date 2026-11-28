#!/usr/bin/env python3
"""Regression tests for audit_sweep.py on synthetic sources.

Run: python3 scripts/test_audit_sweep.py
The sample code is invented: no name comes from any audited project.
"""
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SWEEP = pathlib.Path(__file__).with_name("audit_sweep.py")

SAMPLES = {
    "com/example/Alpha.kt": '''package com.example

class Alpha {
    fun load(): Long {
        val delay = 1000L
        val ratio = 0.5f
        try {
            step()
        } catch (e: Exception) { }
        try {
            step()
        } catch (e: Exception) { showError() }
        return delay
    }

    fun step() {}
}
''',
    "com/example/Delta.kt": '''package com.example

import androidx.compose.runtime.mutableStateOf

data class Delta(val url: String = "https://example.test/api/v1")

object Hub {
    var state by mutableStateOf(0)
    val label = "${name.length} items https://example.test/a/b/c/d/e/f/g/h/i"

    companion object {
        val items = ArrayList<String>()
    }
}
''',
    "com/example/Gamma.kt": "package com.example\n\nclass GammaImpl\n\n"
                            "fun Rate.convert(count: Int): Float = this.value * count\n",
    "com/example/Epsilon.kt": '''package com.example

class Epsilon {
    fun apply(command: Command) {
        when (command.screen.screenKey) {
            Keys.Home.value -> open()
        }
    }

    fun prices(rate: Rate) {
        val a = rate.convert(1)
        val b = rate.convert(2)
        val c = rate.convert(3)
        val d = rate.convert(4)
        val e = rate.convert(5)
    }

    fun open() {}
}
''',
}


def sweep(root):
    run = subprocess.run([sys.executable, str(SWEEP), str(root)],
                         capture_output=True, text=True, check=True)
    return run.stdout


def table(out, tag):
    """Rows of one table; a table with nothing prints '(none)'."""
    rows, on = [], False
    for line in out.splitlines():
        if line.startswith("## "):
            on = line.startswith("## " + tag + " ")
        elif on and line:
            rows.append(line)
    return rows


class SweepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = pathlib.Path(cls.tmp.name) / "src"
        for rel, text in SAMPLES.items():
            path = cls.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        cls.out = sweep(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def row(self, tag, marker):
        return next(line for line in table(self.out, tag) if marker in line)

    def test_deterministic(self):
        self.assertEqual(self.out, sweep(self.root))

    def test_suffixed_numbers_are_candidates(self):
        row = self.row("S8", "Alpha.kt")
        self.assertIn("1000L", row)
        self.assertIn("0.5f", row)

    def test_number_at_line_start_is_not_arithmetic(self):
        self.assertIn("in arithmetic/comparison: 0, as argument/assignment: 2", self.row("S8", "Alpha.kt"))

    def test_single_line_empty_catch_is_counted(self):
        self.assertIn("near-empty catch=1", self.row("S9", "Alpha.kt"))

    def test_literal_next_to_a_template_is_kept(self):
        urls = "\n".join(table(self.out, "S4b"))
        self.assertIn("https://example.test/api/v1", urls)
        self.assertIn("https://example.test/a/b/c/d/e/f/g/h/i", urls)

    def test_object_state_is_static_mutable_state(self):
        state = "\n".join(table(self.out, "S11"))
        self.assertIn("mutableStateOf", state)
        self.assertIn("ArrayList<", state)

    def test_open_set_dispatch_is_listed_with_few_arms(self):
        starred = [line for line in table(self.out, "S6") if line.startswith("*")]
        self.assertEqual(len(starred), 1)
        self.assertIn("when (command.screen.screenKey)", starred[0])

    def test_repeated_call_inside_assignments_shows_it(self):
        self.assertIn("convert(): calls=5 files=1, in assignments: 5", self.row("S1", "convert()"))

    def test_impl_is_not_its_own_consumer(self):
        self.assertEqual(table(self.out, "S3"), ["(none)"])


if __name__ == "__main__":
    unittest.main()
