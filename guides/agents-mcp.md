# Agents, MCP servers and tools for models

Updated: 2026-12-23

## What changed in 2026

The current MCP version is `2026-07-28`; most remembered examples are older.

- **No session.** The `initialize` handshake and `Mcp-Session-Id` are gone. A server must answer `server/discover`. To remember something between calls, return an id and accept it back.
- **No questions mid-call.** The tool returns `resultType: "input_required"` with its questions; the client repeats the call with the answers.
- **Serve both.** Older clients only know `initialize`; Claude Code speaks the new version since 2.1.323.
- **Packages.** Python `mcp` 2.x renames `FastMCP` to `MCPServer`: pin `mcp<2` until you move. In TypeScript the new version is only in `@modelcontextprotocol/server`, not in the old `sdk` package.
- **Deprecated:** roots, sampling, protocol logging, the old SSE transport.
- **A broken connection loses the call** and the client resends it. Give every tool that writes or pays a request key, so repeats do nothing.

## Descriptions a model picks correctly

- Say when to use it, when not, what each parameter means and what it does not return: three or four sentences (Anthropic).
- Put the user's own words first. Claude Code's tool search reads only 4,096 characters. For Codex, the first 512 characters of the server's instructions must stand alone.
- Prefix names by service (`shop_find_order`). Claude Code drops a tool whose full name, `mcp__server__tool`, passes 128 characters.
- One tool with an `action` beats five near-twins. Keep reading and writing apart: approval is set per tool.
- Set `readOnlyHint` on every tool that only reads; the default means "may destroy".
- Never ask for the model's reasoning in a parameter: Claude can refuse.
- On failure return `isError: true`, what was wrong and a correct example.

## Limits

- **Tools loaded at once:** Claude picks worse past 30 to 50; OpenAI suggests under 20. Claude Code and Antigravity load them on demand; keep the three to five most used loaded.
- **One result in Claude Code:** 25,000 tokens; over 50,000 characters goes to a file.
- **One call:** Codex 60 seconds, Antigravity 180, Claude Code five silent minutes over HTTP. For slow work, return an id and add a status tool. The official form, the Tasks extension (`io.modelcontextprotocol/tasks`), works only when the request announces it (Claude Code since 2.1.304), so keep the status tool.
- List tools in a fixed order, or the prompt cache is lost.

## Test it for real

1. `npx @modelcontextprotocol/inspector --cli <start command> --method tools/list --strict` checks the schemas. Add `--protocol-era modern`, or only the old version is tested.
2. Call each tool with good and bad input (`--method tools/call --tool-name X --tool-arg a=1`). Exit code 5: tool error.
3. By hand, keep the input open: a piped `printf` closes it and slow calls fail.
4. Install the packed release in an empty folder and call each tool three times over the connection users get.
5. Give each supported model real tasks needing several calls, without naming the tool. Include some where no tool fits. Count wrong tools and arguments.

## What makes agent products unsafe

- **Private data, outside text and a way to send** in one agent. Take one away.
- **Everything a tool returns is outside text.** So are other servers' descriptions, which can change after approval. In a 2025 test poisoned descriptions worked up to 72.8% of the time, often better on stronger models.
- **Rules only in the prompt.** Put limits in code, next to the action. Checks on the first or last agent miss tools in between.
- **Loose approval.** Show the exact recipient, amount and content; ask again if any changes.
- **Borrowed logins.** Refuse tokens not issued for your server. Knowing an id is not permission: check the owner on every call.
- **Local servers run with all your rights.** Pin the version; pass only the keys it needs.

## More than one agent

Start with one. In a November 2026 test, parallel helpers added 1 to 5 points for about three times the cost. One fresh checker at the end, given the task, the changes and a place to run them, added 6 to 9 points for about a fifth more (other makers' models).
