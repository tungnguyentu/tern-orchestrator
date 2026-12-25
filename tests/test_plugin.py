import json
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "tern-orchestrator"


def load(relative):
    return json.loads((ROOT / relative).read_text())


class PluginPackagingTest(unittest.TestCase):
    def test_both_hosts_describe_the_same_plugin(self):
        claude = load(".claude-plugin/plugin.json")
        codex = load(".codex-plugin/plugin.json")
        for field in ("name", "version", "description"):
            self.assertEqual(claude[field], codex[field], field)
        self.assertEqual(claude["name"], "tern-orchestrator")

    def test_marketplaces_offer_the_plugin_from_the_repo_root(self):
        claude = load(".claude-plugin/marketplace.json")["plugins"]
        codex = load(".agents/plugins/marketplace.json")["plugins"]
        self.assertEqual([p["name"] for p in claude], ["tern-orchestrator"])
        self.assertEqual([p["name"] for p in codex], ["tern-orchestrator"])
        self.assertEqual(claude[0]["source"], "./")
        self.assertEqual(codex[0]["source"], {"source": "local", "path": "./"})

    def test_one_skill_source_serves_plugin_and_standalone_installs(self):
        codex = load(".codex-plugin/plugin.json")
        self.assertEqual((ROOT / codex["skills"]).resolve(), SKILL.parent)
        self.assertEqual([p.parent.name for p in ROOT.rglob("SKILL.md")], ["tern-orchestrator"])
        front_matter = (SKILL / "SKILL.md").read_text().split("---")[1]
        self.assertIn("name: tern-orchestrator", front_matter)
        self.assertTrue(os.access(SKILL / "scripts" / "plan.sh", os.X_OK))
        self.assertTrue((SKILL / "agents" / "openai.yaml").is_file())


if __name__ == "__main__":
    unittest.main()
