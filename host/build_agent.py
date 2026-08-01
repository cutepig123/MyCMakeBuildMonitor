import os

AGENT_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "agent")
BUNDLE_PATH = os.path.join(AGENT_DIR, "agent_bundle.js")

FILES = [
    "rpc.js",
    "codec.js",
    "hooks/file_read.js",
    "hooks/proc_create.js",
    "hooks/printf.js",
    "agent.js",
]


def build_agent() -> str:
    chunks = []
    for name in FILES:
        path = os.path.join(AGENT_DIR, name)
        with open(path, "r", encoding="utf-8") as f:
            chunks.append(f.read())
    bundle = "\n".join(chunks)
    with open(BUNDLE_PATH, "w", encoding="utf-8") as f:
        f.write(bundle)
    return BUNDLE_PATH


if __name__ == "__main__":
    print("wrote", build_agent())
