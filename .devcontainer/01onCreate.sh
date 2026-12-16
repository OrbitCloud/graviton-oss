#!/usr/bin/env bash
echo "Running 01onCreate.sh"

echo "export PATH=$PATH:/sbin:/bin:/usr/bin:/usr/sbin" >> ~vscode/.bashrc

# uv manages the venv and installs the Python version pinned in .python-version, so the
# image's own Python version does not matter.
pipx install uv

cp -r ~/.oh-my-zsh/custom/plugins/zsh-autoswitch-virtualenv ~/.oh-my-zsh/custom/plugins/autoswitch_virtualenv
