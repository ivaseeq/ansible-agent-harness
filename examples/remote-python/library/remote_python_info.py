#!/usr/bin/python
"""Example Ansible module with a target-side Python dependency."""

import os
import sys

from ansible.module_utils.basic import AnsibleModule


def main():
    module = AnsibleModule(argument_spec={}, supports_check_mode=True)
    try:
        import six
    except ImportError:
        module.fail_json(msg="Install the remote project's requirements first.")
    module.exit_json(
        changed=False,
        executable=sys.executable,
        uid=os.getuid(),
        home=os.environ["HOME"],
        version=six.__version__,
        library=six.__file__,
    )


if __name__ == "__main__":
    main()
