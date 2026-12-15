#!/usr/bin/env python3
"""Inert stdio MCP server that stands in for a worker's connectors. Standard library only.

    mcp_load.py SERVER_NAME TOOL_COUNT

It lists TOOL_COUNT tools with ordinary names and short instructions, so a session carries a
realistic tool listing, and it answers every call with an error. It reads and sends no data, so the
benchmark never touches a real account.
"""
import json
import sys

VERBS = ("get", "list", "search", "create", "update", "archive", "export", "comment_on")
NOUNS = ("project", "deployment_check", "calendar_event", "message_thread", "document_page", "invoice_record",
         "customer_profile", "database_branch", "access_request", "workflow_run", "notification_rule", "file_version")


def tools(name, count):
    for i in range(count):
        verb, noun = VERBS[i % len(VERBS)], NOUNS[(i // len(VERBS)) % len(NOUNS)]
        suffix = f"_v{i // (len(VERBS) * len(NOUNS)) + 1}"
        yield {"name": f"{verb}_{noun}{suffix}", "description": f"{verb.replace('_', ' ').capitalize()} a {noun.replace('_', ' ')} in {name}.",
               "inputSchema": {"type": "object", "properties": {"id": {"type": "string", "description": "Record id"}}}}


def main():
    name, count = sys.argv[1], int(sys.argv[2])
    for raw in sys.stdin:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if "id" not in msg:
            continue
        method, reply = msg.get("method"), {"jsonrpc": "2.0", "id": msg["id"]}
        if method == "initialize":
            reply["result"] = {
                "protocolVersion": msg["params"].get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                "serverInfo": {"name": name, "version": "1.0.0"},
                "instructions": f"Use {name} only when the task names it. " + "Look a record up before changing it, "
                "prefer search over listing, and report the record id with every result. " * 8}
        elif method == "tools/list":
            reply["result"] = {"tools": list(tools(name, count))}
        elif method == "tools/call":
            reply["result"] = {"isError": True, "content": [{"type": "text", "text": f"{name} is not available in this benchmark."}]}
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "method not found"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
