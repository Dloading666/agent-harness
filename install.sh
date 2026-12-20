#!/bin/sh
# harness 一行安装：克隆仓库、建虚拟环境、装依赖、把 harness 命令链到 ~/.local/bin。
# 用法：curl -fsSL https://raw.githubusercontent.com/Dloading666/agent-harness/main/install.sh | sh
# 再次运行同一行命令即可更新到最新版。
set -eu

REPO_URL="https://github.com/Dloading666/agent-harness.git"
INSTALL_DIR="${HARNESS_HOME:-$HOME/.local/share/agent-harness}"
BIN_DIR="$HOME/.local/bin"
CONFIG_FILE="$HOME/.harness/config.toml"

command -v git >/dev/null 2>&1 || { echo "需要先安装 git"; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "需要先安装 Python 3.11+"; exit 1; }
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "需要 Python 3.11+，当前是 $(python3 --version)"; exit 1; }

if [ -d "$INSTALL_DIR/.git" ]; then
  echo "更新已有安装：$INSTALL_DIR"
  git -C "$INSTALL_DIR" pull --ff-only
else
  echo "下载 harness 到 $INSTALL_DIR"
  mkdir -p "$(dirname "$INSTALL_DIR")"
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

if [ ! -x "$INSTALL_DIR/.venv/bin/python" ]; then
  python3 -m venv "$INSTALL_DIR/.venv"
fi
"$INSTALL_DIR/.venv/bin/pip" install -q -e "$INSTALL_DIR"

mkdir -p "$BIN_DIR"
chmod +x "$INSTALL_DIR/bin/harness"
ln -sf "$INSTALL_DIR/bin/harness" "$BIN_DIR/harness"

if [ ! -f "$CONFIG_FILE" ] && [ ! -f "$INSTALL_DIR/harness.toml" ]; then
  mkdir -p "$(dirname "$CONFIG_FILE")"
  cp "$INSTALL_DIR/harness.toml.example" "$CONFIG_FILE"
  echo "已生成配置文件：$CONFIG_FILE"
  echo "请编辑它，把 api_key 填成你的密钥。"
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "提示：$BIN_DIR 不在 PATH 里，把它加进你的 shell 配置后重开终端。" ;;
esac

echo "安装完成。填好 API Key 后，在任意终端运行：harness"
