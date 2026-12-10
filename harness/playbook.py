"""Read standard YAML playbooks within resource limits."""

import yaml
from yaml.events import AliasEvent, CollectionEndEvent, CollectionStartEvent

MAX_PLAYBOOK_BYTES = 2 * 1024 * 1024


class PlaybookLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        names = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node)
            if not isinstance(key, str) or key in names:
                raise ValueError("YAML mapping keys must be unique strings.")
            names.add(key)
        return super().construct_mapping(node, deep)


def load_playbook(source: str):
    if len(source) > MAX_PLAYBOOK_BYTES or len(source.encode("utf-8")) > MAX_PLAYBOOK_BYTES:
        raise ValueError("The playbook exceeds the size limit.")
    depth = 0
    try:
        for index, event in enumerate(yaml.parse(source, Loader=yaml.SafeLoader)):
            depth += isinstance(event, CollectionStartEvent) - isinstance(event, CollectionEndEvent)
            if isinstance(event, AliasEvent) or depth > 16 or index > 4096:
                raise ValueError("The playbook exceeds the supported YAML structure limits.")
        return yaml.load(source, Loader=PlaybookLoader)
    except yaml.YAMLError:
        raise ValueError("Invalid or unsupported YAML.") from None
