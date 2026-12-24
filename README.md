# Local LLM gateway

Python gateway for a local GGUF model, an Even G2 glasses agent, and a conversation logging website.

## Setup

1. Create a virtualenv and install the Python packages you use for the model backend, plus PyYAML.
2. Copy `config.example.yaml` to `config.yaml` and set the model path and other local paths.
3. Start the logging website and log in with the default username `root` and password `root`.
4. In Settings, change the username and password, then enter the gateway API key, logging API secret, SMTP details, and recovery email. Forgot password stays disabled until the recovery email and SMTP server are saved.
5. After login, the website opens on Logs. Use Chat to talk with the local AI. Chat reads past logs and uses the same tools as the glasses. Logs shows the stored conversation records.
6. In Model, view and edit the system prompt, tools, glasses agent settings, and gateway model settings. Each tool lives in its own folder under `tools/`. Import a `.zip` that contains `tool.json` and `tool.py`; the website unzips it into `tools/`. Use Remove to delete a tool folder. Restart the LLM gateway after changing the model path, context size, or dtype.
7. Start the LLM gateway.

`config.yaml`, `data/`, and `logs/` stay on the local machine and are not part of the repository.
