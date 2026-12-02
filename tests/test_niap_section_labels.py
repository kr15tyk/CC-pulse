import importlib.util
from pathlib import Path

# Other tests replace sys.modules["config"] with a MagicMock, so load the
# real module from disk rather than importing it.
_spec = importlib.util.spec_from_file_location(
    "cc_pulse_real_config", Path(__file__).resolve().parent.parent / "config.py"
)
config = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config)


def test_niap_section_labels_are_proper_singulars():
    assert config.niap_section_label("news") == "News"
    assert config.niap_section_label("events") == "Event"
    assert config.niap_section_label("policies") == "Policy"
