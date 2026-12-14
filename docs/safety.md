---
title: Safety and permissions
---
# Safety and permissions

Craftsman is a developer workflow plugin, not a sandbox or security boundary. Its instructions and hooks guide agent behavior; they do not guarantee that generated code is correct or safe.

## Before installing

- Inspect the source and release history. Review [the manifest](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/.claude-plugin/plugin.json), [hooks](https://github.com/kartikjain-dev/craftsman/tree/main/craftsman-plugin/hooks) and [MCP configuration](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/.mcp.json).
- Try the plugin in a disposable checkout without secrets. Keep normal Claude Code permission prompts enabled.
- Review project setup proposed by /craftsman:init before approving writes. Do not approve unrelated changes.
- Optional graphify integration and MCP servers have their own permissions and data handling. Figma is remote; Chrome DevTools can operate a browser. Review each integration before enabling it. See the [plugin reference](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/README.md).
- Review diffs and execute relevant tests independently. A completion report is not a substitute for evidence.

## Remove

Use Claude Code's plugin manager to disable or uninstall Craftsman, then restart or reload plugins as appropriate. Review any project configuration created with your approval separately; do not delete existing project files blindly.

## Report security issues

Avoid posting credentials, private code, personal data or exploit details in public issues. Check the repository's [Security tab](https://github.com/kartikjain-dev/craftsman/security) for available private reporting options. If no private channel is enabled, request a private contact without disclosing details.
