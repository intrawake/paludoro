from collections.abc import MutableMapping, MutableSequence
import os
from pathlib import Path
import sxpb


def get_config_dir() -> Path:
    paludoro_config_dir = os.getenv("PALUDORO_CONFIG_DIR")
    if paludoro_config_dir:
        return Path(paludoro_config_dir)
    xdg_config_home = os.getenv("XDG_CONFIG_HOME")
    if xdg_config_home:
        return Path(xdg_config_home) / "paludoro"
    return Path.home() / ".config" / "paludoro"


def get_preset_dir() -> Path:
    # src/paludoro/config.py -> src/paludoro -> src -> project_root -> preset
    return Path(__file__).parent.parent.parent / "preset"


def get_resource_path(filename: str) -> Path:
    # Try user config dir first
    user_path = get_config_dir() / filename
    if user_path.exists():
        return user_path
    # Fall back to preset dir
    return get_preset_dir() / filename


def load_config(*, strict: bool = False) -> MutableMapping:
    config_path = get_resource_path("config.sxpb")
    if strict or config_path.exists():
        try:
            loaded = sxpb.load(str(config_path), precise=True)
            if isinstance(loaded, MutableMapping):
                return loaded
            raise ValueError("config.sxpb must be a mapping.")
        except Exception as e:
            if strict:
                raise ValueError(f"config.sxpb: {e}") from e
            print(f"Error loading config from {config_path}: {e}")
    return {}


def load_default_artifacts(
    config: MutableMapping, *, strict: bool = False
) -> dict[str, str]:
    defaults: dict[str, str] = {}

    def add(artipath: str, filename: str):
        if artipath in defaults:
            return
        path = get_resource_path(filename)
        if strict or path.exists():
            content = path.read_text()
            if strict and artipath.endswith(".sxpb"):
                try:
                    sxpb.loads(content, precise=True)
                except sxpb.SxpbParseError as e:
                    raise ValueError(f"{filename}: {e}") from e
            defaults[artipath] = content

    exposed = config.get("expose_filepaths", [])
    if isinstance(exposed, MutableSequence):
        for filename in exposed:
            add(filename, filename)
    elif strict:
        raise ValueError("expose_filepaths must be a list of filenames.")

    agents = config.get("agent_dict", {})
    if not isinstance(agents, MutableMapping):
        raise ValueError("agent_dict must be a mapping.")
    for agent in agents.values():
        if not isinstance(agent, MutableMapping):
            raise ValueError("Each agent must have a configuration mapping.")
        exposed = agent.get("expose_by_artipath", [])
        if isinstance(exposed, MutableSequence):
            for item in exposed:
                if isinstance(item, MutableMapping):
                    for artipath, details in item.items():
                        if isinstance(details, MutableMapping) and "default" in details:
                            add(artipath, details["default"])
    return defaults
