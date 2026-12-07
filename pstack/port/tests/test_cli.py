"""The pstack command, against a throwaway HOME with model detection faked."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

PORT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ROOT = os.path.dirname(os.path.dirname(PORT))
SCRIPT = os.path.join(PORT, "pstack")
BOOTSTRAP = os.path.join(PORT, "bootstrap.sh")
ALL = ["low", "medium", "high", "xhigh", "max"]
DETECTED = {
    "claude": {"cli": True, "models": {m: ALL for m in ("opus", "sonnet", "haiku", "fable")}},
    "codex": {"cli": True, "models": {"gpt-6-astra": ALL, "gpt-6.1-sol": ["low", "medium"]}},
}
PLUGIN_ON = {"enabledPlugins": {"pstack@cursor-plugins": True}}
MARKETPLACE = {"source": "github", "repo": "cursor/plugins"}
PLUGIN_CURRENT = {"command": "update", "outcome": "ok", "plugin": "pstack@cursor-plugins", "scope": "user", "message": "pstack is already at the latest version (0.15.51).", "updateOutcome": "up_to_date", "oldVersion": "0.15.51", "newVersion": "0.15.51"}
PLUGIN_UPDATED = {**PLUGIN_CURRENT, "message": "Updated pstack from 0.15.48 to 0.15.51.", "updateOutcome": "updated", "oldVersion": "0.15.48"}


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Env(unittest.TestCase):
    """A throwaway HOME with faked model detection, shared by the tests below."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        detect = os.path.join(self.tmp, "detect.json")
        with open(detect, "w") as f:
            json.dump(DETECTED, f)
        self.models = os.path.join(self.home, ".agents", "pstack-models.md")
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": self.home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "PSTACK_BIN": os.path.join(self.home, "bin"),
            "PSTACK_DETECT_JSON": detect,
        }

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def pstack(self, *args, script=SCRIPT, code=0):
        proc = subprocess.run([script, *args], capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL)
        if code is not None:
            self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc

    def models_file(self):
        with open(self.models) as f:
            return {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in f if not line.startswith("#"))}

    def links(self, harness):
        d = os.path.join(self.home, f".{harness}", "skills")
        return sorted(n for n in os.listdir(d) if os.path.islink(os.path.join(d, n))) if os.path.isdir(d) else []

    def fake_installed(self, *harnesses):
        detected = {h: DETECTED[h] if h in harnesses else {"cli": False, "models": {}} for h in DETECTED}
        with open(self.env["PSTACK_DETECT_JSON"], "w") as f:
            json.dump(detected, f)

    def doctor(self):
        return json.loads(self.pstack("doctor", "--offline", "--json", code=None).stdout)["findings"]

    def saved_harnesses(self):
        with open(os.path.join(self.home, ".config", "pstack", "state.json")) as f:
            return json.load(f)["harnesses"]

    def symlinks_under_home(self):
        return sorted(os.path.join(p, n) for p, dirs, files in os.walk(self.home) for n in dirs + files if os.path.islink(os.path.join(p, n)))


class CliTest(Env):
    def test_install_links_codex_and_the_command_and_leaves_claude_code_to_upstreams_plugin(self):
        self.assertIn("installed for codex.", self.pstack("install").stdout)
        self.assertIn("poteto-mode", self.links("codex"))
        self.assertEqual(self.links("claude"), [])
        self.assertEqual(os.path.realpath(os.path.join(self.home, "bin", "pstack")), SCRIPT)
        self.assertEqual(self.saved_harnesses(), ["codex"])

    def test_install_for_both_harnesses_on_request(self):
        self.pstack("install", "--claude", "--codex")
        self.assertIn("poteto-mode", self.links("claude"))
        self.assertEqual(self.links("claude"), self.links("codex"))
        self.assertEqual(self.saved_harnesses(), ["claude", "codex"])

    def test_install_for_codex_only(self):
        self.pstack("install", "--codex")
        self.assertEqual(self.links("claude"), [])
        self.assertIn("poteto-mode", self.links("codex"))
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--yes")
        self.assertEqual(self.models_file()["interrogate reviewers"], "codex:gpt-6-astra@high, codex:gpt-6.1-sol@medium")

    def test_coding_roles_move_to_gpt_6_2_sol_once_codex_offers_it(self):
        self.pstack("install", "--codex")
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--set", "hillclimb=codex:gpt-6-astra", "--set", "bug-fix=codex:gpt-6.1-sol, codex:gpt-6-astra", "--yes")
        self.assertEqual(self.models_file()["feature, refactoring"], "codex:gpt-6.1-sol@medium")
        detected = json.loads(json.dumps(DETECTED))
        detected["codex"]["models"].update({"gpt-6.2-sol": ALL, "gpt-6.2-astra": ALL})
        with open(self.env["PSTACK_DETECT_JSON"], "w") as f:
            json.dump(detected, f)
        out = json.loads(self.pstack("configure", "--json", "--yes").stdout)
        self.assertEqual(out["kept_overrides"], ["bug-fix", "hillclimb"])
        self.assertEqual(out["upgraded"], ["bug-fix: codex:gpt-6.1-sol -> codex:gpt-6.2-sol"])
        roles = self.models_file()
        self.assertEqual(roles["feature, refactoring"], "codex:gpt-6.2-sol@xhigh")
        self.assertEqual(roles["bug-fix"], "codex:gpt-6.2-sol@xhigh, codex:gpt-6-astra@xhigh")
        self.assertEqual(roles["swarm workers"], "codex:gpt-6.2-sol@high")
        self.assertEqual(roles["hillclimb"], "codex:gpt-6-astra@xhigh")
        self.assertEqual(roles["judgment and prose"], "codex:gpt-6-astra@xhigh")
        self.assertEqual(roles["interrogate reviewers"], "codex:gpt-6-astra@high, codex:gpt-6.2-sol@high")
        self.pstack("configure", "--set", "judgment and prose=codex:gpt-6.2-astra", "--yes")
        self.assertEqual(self.models_file()["judgment and prose"], "codex:gpt-6.2-astra@xhigh")

    def test_configure_drops_upstreams_retired_roles_and_the_unlimited_budget(self):
        self.pstack("install", "--codex")
        with open(self.models, "w") as f:
            f.write("# budget: unlimited (max)\nhardest tasks: codex:gpt-6-astra@max\nreflect tooling: codex:gpt-6.1-sol@medium\n")
        out = json.loads(self.pstack("configure", "--foreign-seats", "off", "--json", "--yes").stdout)
        self.assertEqual((out["budget"], out["previous"]["budget"]), ("large", "unlimited"))
        self.assertEqual(out["dropped"], ["hardest tasks", "reflect tooling"])
        roles = self.models_file()
        self.assertEqual(roles["judgment and prose"], "codex:gpt-6-astra@xhigh")
        self.assertNotIn("hardest tasks", roles)
        self.assertIn("# budget: large (xhigh)", open(self.models).read())
        self.pstack("configure", "--budget", "unlimited", "--yes", code=2)
        refused = self.pstack("configure", "--set", "bug-fix=codex:gpt-6-astra@max", "--yes", code=1)
        self.assertIn("no role runs above it", refused.stderr)

    def test_install_with_only_claude_installed_points_to_upstreams_plugin_and_links_nothing(self):
        self.fake_installed("claude")
        proc = self.pstack("install", code=1)
        self.assertIn("/plugin install pstack@cursor-plugins", proc.stderr)
        self.assertIn("--claude", proc.stderr)
        self.assertEqual(self.symlinks_under_home(), [])

    def test_the_claude_flag_still_installs_this_fork_into_claude_code_and_doctor_suggests_upstream(self):
        self.fake_installed("claude")
        self.assertIn("installed for claude.", self.pstack("install", "--claude").stdout)
        self.assertIn("poteto-mode", self.links("claude"))
        self.assertEqual(self.links("codex"), [])
        self.assertEqual(self.saved_harnesses(), ["claude"])
        superseded = [f for f in self.doctor() if "upstream's pstack plugin" in f["message"]]
        self.assertEqual([f["level"] for f in superseded], ["warn"])
        self.assertIn("/plugin install pstack@cursor-plugins", superseded[0]["fix"])
        self.assertIn("pstack install --codex", superseded[0]["fix"])

    def test_install_with_only_codex_installed_skips_claude(self):
        self.fake_installed("codex")
        self.assertIn("installed for codex.", self.pstack("install").stdout)
        self.assertIn("poteto-mode", self.links("codex"))
        self.assertEqual(self.links("claude"), [])
        self.assertEqual(self.saved_harnesses(), ["codex"])
        self.pstack("doctor", "--offline")

    def test_install_with_no_harness_cli_asks_for_one_and_links_nothing(self):
        self.fake_installed()
        proc = self.pstack("install", code=1)
        self.assertIn("--claude", proc.stderr)
        self.assertIn("--codex", proc.stderr)
        self.assertEqual(self.symlinks_under_home(), [])

    def test_install_with_a_flag_installs_without_the_cli(self):
        self.fake_installed()
        self.assertIn("installed for codex.", self.pstack("install", "--codex").stdout)
        self.assertEqual(self.links("claude"), [])
        self.assertIn("poteto-mode", self.links("codex"))

    def test_saved_choice_wins_over_the_installed_clis(self):
        self.pstack("install", "--claude")
        self.assertEqual(self.links("codex"), [])
        self.pstack("install")
        self.assertEqual(self.saved_harnesses(), ["claude"])
        self.assertEqual(self.links("codex"), [])

    def test_doctor_points_an_installed_claude_code_to_upstreams_plugin(self):
        self.pstack("install")
        findings = self.doctor()
        claude = [f for f in findings if f["message"].startswith("claude is installed")]
        self.assertEqual([f["level"] for f in claude], ["ok"])
        self.assertIn("/plugin install pstack@cursor-plugins", claude[0]["fix"])
        self.assertFalse(any("pstack install --claude" in (f["fix"] or "") + f["message"] for f in findings))

    def test_doctor_notes_an_installed_codex_that_pstack_is_not_set_up_for(self):
        self.fake_installed("claude")
        self.pstack("install", "--claude")
        self.fake_installed("claude", "codex")
        codex = [f for f in self.doctor() if f["message"].startswith("codex is installed")]
        self.assertEqual([f["level"] for f in codex], ["ok"])
        self.assertIn("pstack install --codex", codex[0]["message"])

    def test_doctor_stops_suggesting_upstreams_plugin_once_it_is_enabled(self):
        self.fake_installed("claude")
        self.pstack("install", "--claude")
        with open(os.path.join(self.home, ".claude", "settings.json"), "w") as f:
            json.dump({"enabledPlugins": {"pstack@cursor-plugins": True}}, f)
        superseded = [f for f in self.doctor() if "upstream's pstack plugin" in f["message"]]
        self.assertNotIn("/plugin install", superseded[0]["fix"])
        self.assertIn("pstack install --codex", superseded[0]["fix"])
        self.fake_installed("claude", "codex")
        self.pstack("install", "--codex")
        claude = [f for f in self.doctor() if f["message"].startswith("claude is installed")]
        self.assertEqual([(f["level"], f["fix"]) for f in claude], [("ok", None)])

    def test_moving_from_claude_code_to_codex_adds_codex_defaults_to_the_choices_kept(self):
        self.fake_installed("claude")
        self.pstack("install", "--claude")
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--yes")
        self.fake_installed("claude", "codex")
        self.pstack("install", "--codex")
        stranded = [f for f in self.doctor() if f["message"].startswith("no entry in the models file can run in codex")]
        self.assertEqual([f["level"] for f in stranded], ["warn"])
        self.assertIn("added codex's defaults", self.pstack("configure", "--yes").stdout)
        roles = self.models_file()
        self.assertEqual(roles["swarm workers"], "claude:sonnet@high, codex:gpt-6.1-sol@medium")
        self.assertEqual(roles["interrogate reviewers"], "claude:opus@high, claude:sonnet@high, codex:gpt-6-astra@high, codex:gpt-6.1-sol@medium")
        self.assertFalse([f for f in self.doctor() if f["message"].startswith("no entry in the models file")])
        written = open(self.models).read()
        self.assertNotIn("added codex's defaults", self.pstack("configure", "--yes").stdout)
        self.assertEqual(open(self.models).read(), written)

    def test_doctor_and_status_say_so_when_no_harness_is_selected(self):
        self.fake_installed()
        out = self.pstack("doctor", "--offline", code=1).stdout
        self.assertIn("pstack is not set up for any harness", out)
        self.assertIn("/plugin install pstack@cursor-plugins", out)
        self.assertIn("harnesses: none selected", self.pstack("status").stdout)

    def test_a_codex_install_seats_claude_only_while_foreign_seats_are_on(self):
        self.pstack("install")
        self.pstack("configure", "--budget", "large", "--foreign-seats", "on", "--yes")
        self.assertEqual(self.models_file()["interrogate reviewers"], "claude:opus@high, codex:gpt-6-astra@high")
        self.assertEqual(self.models_file()["swarm workers"], "claude:sonnet@high, codex:gpt-6.1-sol@medium")
        self.assertEqual(self.links("claude"), [])
        text = open(self.models).read().replace("bug-fix: claude:sonnet@xhigh", "bug-fix: claude:gpt-9@xhigh")
        with open(self.models, "w") as f:
            f.write(text)
        self.assertIn("bug-fix: claude:gpt-9@xhigh is not an available model", self.pstack("doctor", "--offline", code=1).stdout)
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--set", "bug-fix=codex:gpt-6.1-sol", "--yes")
        self.assertEqual(self.models_file()["interrogate reviewers"], "codex:gpt-6-astra@high, codex:gpt-6.1-sol@medium")
        self.assertEqual(self.models_file()["swarm workers"], "codex:gpt-6.1-sol@medium")

    def test_configure_applies_budget_foreign_seats_and_effort_limits(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--budget", "medium", "--foreign-seats", "off", "--yes")
        roles = self.models_file()
        self.assertEqual(roles["foreign seats"], "off")
        self.assertEqual(roles["bug-fix"], "claude:sonnet@high, codex:gpt-6.1-sol@medium")
        self.assertEqual(roles["interrogate reviewers"], "claude:opus@medium, claude:sonnet@medium, codex:gpt-6-astra@medium, codex:gpt-6.1-sol@medium")
        self.assertEqual(roles["swarm workers"], "claude:sonnet@medium, codex:gpt-6.1-sol@medium")
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".claude", "agents", "pstack-effort-high.md")))
        self.pstack("configure", "--budget", "large", "--foreign-seats", "on", "--yes")
        self.assertEqual(self.models_file()["bug-fix"], "claude:sonnet@xhigh, codex:gpt-6.1-sol@medium")
        self.assertEqual(self.models_file()["interrogate reviewers"], "claude:opus@high, codex:gpt-6-astra@high")
        agents = os.path.join(self.home, ".claude", "agents")
        self.assertEqual({f for f in os.listdir(agents) if f.startswith("pstack-effort-")}, {f"pstack-effort-{e}.md" for e in ("low", "medium", "high", "xhigh", "max")})

    def test_configure_keeps_your_overrides_and_drops_retired_roles(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--yes")
        with open(self.models, "a") as f:
            f.write("how critics: claude:opus@xhigh\n")
        text = open(self.models).read().replace("swarm workers: claude:sonnet@high, codex:gpt-6.1-sol@medium", "swarm workers: claude:haiku@high")
        with open(self.models, "w") as f:
            f.write(text)
        out = json.loads(self.pstack("configure", "--budget", "small", "--json", "--yes").stdout)
        self.assertEqual(out["kept_overrides"], ["swarm workers"])
        self.assertEqual(out["dropped"], ["how critics"])
        roles = self.models_file()
        self.assertEqual(roles["swarm workers"], "claude:haiku@low")
        self.assertNotIn("how critics", roles)

    def test_configure_writes_pull_requests_ready_by_default(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--yes")
        self.assertEqual(self.models_file()["pull requests"], "ready")

    def test_configure_keeps_a_draft_pull_requests_line(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--pull-requests", "draft", "--yes")
        self.assertEqual(self.models_file()["pull requests"], "draft")
        out = json.loads(self.pstack("configure", "--yes", "--json").stdout)
        self.assertEqual(out["dropped"], [])
        self.assertEqual(self.models_file()["pull requests"], "draft")
        self.pstack("configure", "--pull-requests", "ready", "--yes")
        self.assertEqual(self.models_file()["pull requests"], "ready")

    def test_configure_dry_run_reports_pull_requests(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--pull-requests", "draft", "--yes")
        out = json.loads(self.pstack("configure", "--dry-run", "--json").stdout)
        self.assertEqual(out["pull_requests"], "draft")
        self.assertEqual(out["previous"]["pull_requests"], "draft")
        out = json.loads(self.pstack("configure", "--pull-requests", "ready", "--dry-run", "--json").stdout)
        self.assertEqual(out["pull_requests"], "ready")
        self.assertEqual(self.models_file()["pull requests"], "draft")

    def test_configure_will_not_write_an_unavailable_model(self):
        self.pstack("install")
        proc = self.pstack("configure", "--set", "bug-fix=codex:gpt-9", "--yes", code=2)
        self.assertIn("needs a choice: bug-fix: codex:gpt-9 is not available", proc.stdout)
        self.assertFalse(os.path.exists(self.models))
        self.pstack("configure", "--set", "bug-fix=codex:gpt-9", "--yes", "--force")
        self.assertEqual(self.models_file()["bug-fix"], "codex:gpt-9@xhigh")
        self.pstack("configure", "--set", "not a role=claude:opus", "--yes", code=1)

    def test_doctor_finds_what_install_and_configure_fix(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--yes")
        self.pstack("doctor", "--offline")
        os.remove(os.path.join(self.home, ".claude", "skills", "how"))
        self.assertIn("not linked", self.pstack("doctor", "--offline", code=1).stdout)
        self.pstack("install")
        os.remove(os.path.join(self.home, ".claude", "agents", "pstack-effort-xhigh.md"))
        self.assertIn("effort agents", self.pstack("doctor", "--offline", code=1).stdout)
        self.pstack("install")
        text = open(self.models).read().replace("bug-fix: claude:sonnet@xhigh", "bug-fix: claude:gpt-9@xhigh")
        with open(self.models, "w") as f:
            f.write(text)
        self.assertIn("bug-fix: claude:gpt-9@xhigh is not an available model", self.pstack("doctor", "--offline", code=1).stdout)

    def test_read_rules_merge_into_existing_settings(self):
        settings = os.path.join(self.home, ".claude", "settings.json")
        os.makedirs(os.path.dirname(settings))
        with open(settings, "w") as f:
            json.dump({"model": "opus", "permissions": {"allow": ["Bash(ls:*)", f"Read({ROOT}/**)"]}}, f)
        self.pstack("install", "--claude", "--claude-read-rules")
        with open(settings) as f:
            data = json.load(f)
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["permissions"]["allow"], [
            "Bash(ls:*)",
            "Read(~/.agents/pstack/**)",
            "Read(~/.agents/pstack-models.md)",
            "Read(~/.claude/skills/**)",
            f"Read(/{ROOT}/**)",
        ])

    def test_doctor_flags_read_rules_that_never_matched(self):
        self.fake_installed("claude")
        self.pstack("install", "--claude")
        with open(os.path.join(self.home, ".claude", "settings.json"), "w") as f:
            json.dump({"permissions": {"allow": ["Read(~/.agents/pstack/**)", "Read(~/.claude/skills/**)", f"Read({ROOT}/**)"]}}, f)
        self.assertIn("Claude Code will ask before reading pstack's files", self.pstack("doctor", "--offline").stdout)
        self.pstack("install", "--claude-read-rules")
        self.assertNotIn("Claude Code will ask before reading pstack's files", self.pstack("doctor", "--offline").stdout)

    def test_uninstall_removes_everything_it_made(self):
        self.pstack("install", "--claude", "--codex")
        self.pstack("configure", "--budget", "large", "--foreign-seats", "off", "--yes")
        self.pstack("uninstall")
        for d in (".claude", ".codex", ".agents", "bin"):
            found = [os.path.join(p, n) for p, dirs, files in os.walk(os.path.join(self.home, d)) for n in dirs + files if os.path.islink(os.path.join(p, n))]
            self.assertEqual(found, [], d)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "agents", "pstack-effort-xhigh.md")))
        self.assertTrue(os.path.exists(self.models))
        self.pstack("uninstall", "--purge", "--yes")
        self.assertFalse(os.path.exists(self.models))


class ReleaseTest(Env):
    """update and bootstrap.sh, against a small release repository with tags v0.1.0 and v0.2.0."""

    def setUp(self):
        super().setUp()
        src = os.path.join(self.tmp, "src")
        ignore = shutil.ignore_patterns("node_modules", "__pycache__", ".DS_Store")
        for name in ("pstack", "cursor-team-kit"):
            shutil.copytree(os.path.join(ROOT, name), os.path.join(src, name), ignore=ignore)
        git(src, "init", "-q", "-b", "main")
        git(src, "add", "-A")
        git(src, "commit", "-qm", "first release")
        git(src, "tag", "v0.1.0")
        for message in ("second release", "unreleased work"):
            with open(os.path.join(src, "pstack", "port", "README.md"), "a") as f:
                f.write(f"\n{message}\n")
            git(src, "commit", "-qam", message)
            if message == "second release":
                git(src, "tag", "v0.2.0")
        self.remote = os.path.join(self.tmp, "remote.git")
        git(self.tmp, "clone", "-q", "--bare", src, self.remote)

    def test_bootstrap_installs_the_newest_release(self):
        managed = os.path.join(self.home, ".local", "share", "pstack")
        self.env.update(PSTACK_REPO=self.remote, PSTACK_HOME=managed)
        subprocess.run(["bash", BOOTSTRAP], env=self.env, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(git(managed, "describe", "--tags").strip(), "v0.2.0")
        self.assertEqual(os.path.realpath(os.path.join(self.home, "bin", "pstack")), os.path.join(managed, "pstack", "port", "pstack"))
        self.assertEqual(os.path.realpath(os.path.join(self.home, ".codex", "skills", "how")), os.path.join(managed, "pstack", "skills", "how"))
        self.assertFalse(os.path.lexists(os.path.join(self.home, ".claude", "skills", "how")))

    def tag_stray_names_on_the_tip(self):
        for name in ("v0.9", "v1.0.0-rc.1"):
            git(self.remote, "tag", name, "main")

    def test_bootstrap_ignores_tags_that_are_not_plain_vX_Y_Z(self):
        self.tag_stray_names_on_the_tip()
        managed = os.path.join(self.home, ".local", "share", "pstack")
        self.env.update(PSTACK_REPO=self.remote, PSTACK_HOME=managed)
        subprocess.run(["bash", BOOTSTRAP], env=self.env, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(git(managed, "describe", "--tags").strip(), "v0.2.0")

    def test_bootstrap_without_any_plain_tag_follows_the_default_branch(self):
        for name in ("v0.1.0", "v0.2.0"):
            git(self.remote, "tag", "-d", name)
        self.tag_stray_names_on_the_tip()
        managed = os.path.join(self.home, ".local", "share", "pstack")
        self.env.update(PSTACK_REPO=self.remote, PSTACK_HOME=managed)
        subprocess.run(["bash", BOOTSTRAP], env=self.env, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(git(managed, "rev-parse", "--abbrev-ref", "HEAD").strip(), "main")

    def test_bootstrap_refuses_a_home_inside_agents_skills(self):
        self.env.update(PSTACK_REPO=self.remote, PSTACK_HOME=os.path.join(self.home, ".agents", "skills", "pstack"))
        proc = subprocess.run(["bash", BOOTSTRAP], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("inside ~/.agents/skills", proc.stderr)

    def test_update_moves_to_the_newest_release_then_the_tip(self):
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", self.remote, clone)
        git(clone, "checkout", "-q", "v0.1.0")
        script = os.path.join(clone, "pstack", "port", "pstack")
        self.pstack("install", script=script)
        self.assertIn("v0.1.0 -> v0.2.0", self.pstack("update", script=script).stdout)
        self.pstack("update", "--head", script=script)
        self.assertEqual(git(clone, "log", "-1", "--format=%s").strip(), "unreleased work")

    def test_update_finishes_with_the_new_release_code(self):
        src = os.path.join(self.tmp, "src")
        script = os.path.join(src, "pstack", "port", "pstack")
        with open(script) as f:
            text = f.read()
        with open(script, "w") as f:
            f.write(text.replace("def cmd_doctor(args):\n", "def cmd_doctor(args):\n    print(\"doctor from v0.3.0\")\n", 1))
        git(src, "commit", "-qam", "third release")
        git(src, "tag", "v0.3.0")
        git(src, "push", "-q", self.remote, "main", "v0.3.0")
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", self.remote, clone)
        git(clone, "checkout", "-q", "v0.2.0")
        script = os.path.join(clone, "pstack", "port", "pstack")
        self.pstack("install", script=script)
        out = self.pstack("update", script=script).stdout
        self.assertIn("v0.2.0 -> v0.3.0", out)
        self.assertIn("doctor from v0.3.0", out)

    def test_update_ignores_tags_that_are_not_plain_vX_Y_Z(self):
        self.tag_stray_names_on_the_tip()
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", self.remote, clone)
        git(clone, "checkout", "-q", "v0.1.0")
        script = os.path.join(clone, "pstack", "port", "pstack")
        self.pstack("install", script=script)
        self.assertIn("v0.1.0 -> v0.2.0", self.pstack("update", script=script).stdout)

    def test_doctor_does_not_offer_a_tag_that_is_not_plain_vX_Y_Z(self):
        self.tag_stray_names_on_the_tip()
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", self.remote, clone)
        git(clone, "checkout", "-q", "v0.2.0")
        script = os.path.join(clone, "pstack", "port", "pstack")
        self.pstack("install", script=script)
        self.assertNotIn("is available", self.pstack("doctor", script=script).stdout)

    def test_update_with_no_harness_cli_links_nothing(self):
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", self.remote, clone)
        detected = {h: {"cli": False, "models": {}} for h in DETECTED}
        with open(self.env["PSTACK_DETECT_JSON"], "w") as f:
            json.dump(detected, f)
        proc = self.pstack("update", script=os.path.join(clone, "pstack", "port", "pstack"), code=1)
        self.assertIn("--claude", proc.stderr)
        links = [os.path.join(p, n) for p, dirs, files in os.walk(self.home) for n in dirs + files if os.path.islink(os.path.join(p, n))]
        self.assertEqual(links, [])

    def test_update_never_moves_a_branch_clone_back_to_an_older_release(self):
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", self.remote, clone)
        script = os.path.join(clone, "pstack", "port", "pstack")
        self.pstack("install", script=script)
        self.pstack("update", script=script)
        self.assertEqual(git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        self.assertEqual(git(clone, "log", "-1", "--format=%s").strip(), "unreleased work")

    def claude_plugin_setup(self, settings, stdout, code=0):
        """A clone with a fake claude first on PATH, which logs its arguments and prints stdout. Returns the clone's script."""
        fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(fakebin, exist_ok=True)
        self.claude_log = os.path.join(self.tmp, "claude.log")
        fake = os.path.join(fakebin, "claude")
        with open(fake, "w") as f:
            f.write(f"#!/bin/sh\necho \"$*\" >> '{self.claude_log}'\ncat <<'EOF'\n{stdout}\nEOF\nexit {code}\n")
        os.chmod(fake, 0o755)
        self.env["PATH"] = fakebin + os.pathsep + self.env["PATH"]
        self.settings = os.path.join(self.home, ".claude", "settings.json")
        os.makedirs(os.path.dirname(self.settings), exist_ok=True)
        with open(self.settings, "w") as f:
            json.dump(settings, f, indent=2)
            f.write("\n")
        clone = os.path.join(self.tmp, "clone")
        script = os.path.join(clone, "pstack", "port", "pstack")
        if not os.path.exists(clone):
            git(self.tmp, "clone", "-q", self.remote, clone)
            self.pstack("install", script=script)
        return script

    def claude_calls(self):
        if not os.path.exists(self.claude_log):
            return []
        with open(self.claude_log) as f:
            return f.read().splitlines()

    def settings_bytes(self):
        with open(self.settings, "rb") as f:
            return f.read()

    def test_update_updates_claude_codes_pstack_plugin_and_approves_nothing(self):
        script = self.claude_plugin_setup(PLUGIN_ON, json.dumps(PLUGIN_UPDATED))
        out = self.pstack("update", script=script).stdout
        self.assertIn("Claude Code's pstack plugin 0.15.48 -> 0.15.51.", out)
        self.assertIn("/reload-plugins", out)
        self.assertEqual(self.claude_calls(), ["plugin update --json --scope user pstack@cursor-plugins"])

    def test_update_says_when_claude_codes_pstack_plugin_is_current(self):
        script = self.claude_plugin_setup(PLUGIN_ON, json.dumps(PLUGIN_CURRENT))
        self.assertIn("Claude Code's pstack plugin 0.15.51 is current.", self.pstack("update", script=script).stdout)

    def test_update_reads_the_result_line_after_other_claude_output(self):
        script = self.claude_plugin_setup(PLUGIN_ON, "Checking for updates for plugin \"pstack@cursor-plugins\"\n" + json.dumps(PLUGIN_UPDATED))
        self.assertIn("Claude Code's pstack plugin 0.15.48 -> 0.15.51.", self.pstack("update", script=script).stdout)

    @unittest.skipIf(os.geteuid() == 0, "root ignores directory permissions")
    def test_update_warns_and_still_updates_when_it_cannot_write_claude_settings(self):
        script = self.claude_plugin_setup({**PLUGIN_ON, "extraKnownMarketplaces": {"cursor-plugins": {"source": MARKETPLACE}}}, json.dumps(PLUGIN_CURRENT))
        before = self.settings_bytes()
        settings_dir = os.path.dirname(self.settings)
        os.chmod(settings_dir, 0o555)
        try:
            out = self.pstack("update", script=script).stdout
        finally:
            os.chmod(settings_dir, 0o755)
        self.assertIn("warn: could not turn on Claude Code auto-update", out)
        self.assertIn("Claude Code's pstack plugin 0.15.51 is current.", out)
        self.assertEqual(self.settings_bytes(), before)

    def test_a_failed_claude_code_plugin_update_warns_and_leaves_the_exit_code_alone(self):
        failed = {"command": "update", "outcome": "error", "message": "Could not reach the marketplace."}
        cases = [
            (1, json.dumps(failed), "Could not reach the marketplace"),
            (1, "not json", "claude exited with status 1"),
            (0, "not json", "unreadable output"),
            (0, json.dumps({**PLUGIN_CURRENT, "refreshFailed": True, "message": "Marketplace fetch failed."}), "Marketplace fetch failed"),
            (0, json.dumps({**PLUGIN_CURRENT, "updateOutcome": "skipped", "message": "Skipped: pinned."}), "Skipped: pinned"),
        ]
        for code, stdout, reason in cases:
            with self.subTest(code=code, stdout=stdout):
                script = self.claude_plugin_setup(PLUGIN_ON, stdout, code)
                out = self.pstack("update", script=script).stdout
                self.assertIn(f"warn: could not update Claude Code's pstack plugin: {reason}. Run claude plugin update pstack@cursor-plugins yourself.", out)

    def test_update_leaves_claude_code_alone_while_pstack_is_not_enabled_there(self):
        script = self.claude_plugin_setup({"enabledPlugins": {"pstack@cursor-plugins": False}, "extraKnownMarketplaces": {"cursor-plugins": {"source": MARKETPLACE}}}, json.dumps(PLUGIN_UPDATED))
        before = self.settings_bytes()
        out = self.pstack("update", script=script).stdout
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(self.settings_bytes(), before)
        self.assertNotIn("Claude Code's pstack plugin", out)
        self.assertNotIn("auto-update", out)

    def test_update_turns_on_auto_update_for_the_marketplace_once(self):
        settings = {**PLUGIN_ON, "model": "opus", "extraKnownMarketplaces": {"cursor-plugins": {"source": MARKETPLACE}, "other": {"source": MARKETPLACE, "autoUpdate": False}}}
        script = self.claude_plugin_setup(settings, json.dumps(PLUGIN_CURRENT))
        os.chmod(self.settings, 0o640)
        out = self.pstack("update", script=script).stdout
        self.assertIn("turned on Claude Code auto-update for the cursor-plugins marketplace", out)
        expected = json.loads(json.dumps(settings))
        expected["extraKnownMarketplaces"]["cursor-plugins"]["autoUpdate"] = True
        self.assertEqual(self.settings_bytes(), (json.dumps(expected, indent=2) + "\n").encode())
        self.assertEqual(os.stat(self.settings).st_mode & 0o777, 0o640)
        self.assertEqual(os.listdir(os.path.dirname(self.settings)), ["settings.json"])
        written = self.settings_bytes()
        self.assertNotIn("turned on", self.pstack("update", script=script).stdout)
        self.assertEqual(self.settings_bytes(), written)

    def test_update_keeps_auto_update_off_when_you_turned_it_off(self):
        script = self.claude_plugin_setup({**PLUGIN_ON, "extraKnownMarketplaces": {"cursor-plugins": {"source": MARKETPLACE, "autoUpdate": False}}}, json.dumps(PLUGIN_CURRENT))
        before = self.settings_bytes()
        out = self.pstack("update", script=script).stdout
        self.assertEqual(self.settings_bytes(), before)
        self.assertNotIn("auto-update", out)

    def test_update_points_to_the_plugin_menu_when_the_marketplace_has_no_settings_entry(self):
        script = self.claude_plugin_setup({**PLUGIN_ON, "extraKnownMarketplaces": {"other": {"source": MARKETPLACE}}}, json.dumps(PLUGIN_CURRENT))
        before = self.settings_bytes()
        out = self.pstack("update", script=script).stdout
        self.assertEqual(self.settings_bytes(), before)
        self.assertIn("run /plugin, open Marketplaces, select cursor-plugins, and choose Enable auto-update", out)


if __name__ == "__main__":
    unittest.main()
