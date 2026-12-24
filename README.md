# Local LLM gateway

Python gateway for a local GGUF model, an Even G2 glasses agent, and a conversation logging website.

## Setup

1. Create a virtualenv and install the Python packages you use for the model backend, plus PyYAML.
2. Copy `config.example.yaml` to `config.yaml` and set the model path and other local paths.
3. Start the logging website, open it, and create the first username and password.
4. In Settings, enter the gateway API key, logging API secret, SMTP details, and recovery email.
5. Start the LLM gateway.

`config.yaml`, `data/`, and `logs/` stay on the local machine and are not part of the repository.
