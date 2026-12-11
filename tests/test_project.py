import unittest

from ansible_agent_harness.project import project_args, project_revision, requirements_match


class ProjectInputsTest(unittest.TestCase):
    def test_revision_binds_paths_content_and_entrypoint(self):
        files = {"site.yml": "- hosts: all\n", "role.yml": "---\n"}
        expected = project_revision(files, "site.yml")
        self.assertEqual(expected, project_revision(dict(reversed(files.items())), "site.yml"))
        self.assertNotEqual(expected, project_revision(files, "role.yml"))
        self.assertNotEqual(expected, project_revision({**files, "role.yml": "---"}, "site.yml"))
        self.assertNotEqual(
            expected,
            project_revision({"site.yml": files["site.yml"], "other.yml": "---\n"}, "site.yml"),
        )

    def test_rejects_paths_and_args_outside_contract(self):
        for path in ("../site", "/home", "a//b", "a/./b", "boot.yml/nested"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                project_revision({"boot.yml": "", path: ""}, "boot.yml")
        for args in (
            ["-i", "inventory"],
            ["--limit", "@file"],
            ["--tags"],
            ["--tags", "x", "--tags", "x"],
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                project_args(args)

    def test_exact_requirements(self):
        source = "collections:\n  - {name: ansible.posix, version: 2.1.0}"
        self.assertFalse(requirements_match(source, {}))
        self.assertTrue(requirements_match(source, {"ansible.posix": "2.1.0"}))
