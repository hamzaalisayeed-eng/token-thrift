# Prompt caching facts that change what is worth fixing

Checked on 2026-12-23 against the official pages. Prices and defaults move, so re-read them before quoting a number:
<https://platform.claude.com/docs/en/build-with-claude/prompt-caching.md> and <https://code.claude.com/docs/en/prompt-caching.md>.

## Prices relative to base input

| Token kind | Multiplier |
| :- | :- |
| Uncached input | 1 |
| Cache write, 5-minute lifetime | 1.25 |
| Cache write, 1-hour lifetime | 2 |
| Cache read, most models | 0.1 |
| Cache read, Opus and Sonnet 5.5 and 5.6 | 0.05 |
| Cache read, Fable and Mythos 5.1 and 5.2 | 0.025 |
| Output, thinking included | 5 (every model in the table on that date) |

How a subscription plan weighs these against its limits is not published. Do not present these ratios as the limit formula.

## Lifetime

- Using a cached prefix renews it at no extra cost.
- Claude Code on a subscription, within plan usage: main conversation 1 hour, subagents 5 minutes.
- API key, cloud provider, or usage credits past the limit: 5 minutes for both.
- Override: `promptCacheTtl` and `subagentPromptCacheTtl` settings (`5m` or `1h`, Claude Code 2.1.242+). The hour costs more to write, so it pays off only when pauses are longer than 5 minutes.

## What makes the next request pay again

- Switching model. `opusplan` does this each time plan mode toggles, and so does a skill with a different `model`.
- Changing effort, on older models. On Fable 5.1+, Opus 5.5+, Sonnet 5.5+ and Haiku 5.5 with an API key or subscription, the cache is kept by default.
- Turning fast mode on or off.
- Adding or removing MCP tools when tool search is off. With tool search (the default on supported models) tools are deferred and the cache is kept.
- Denying a whole tool, when tool search is off.
- Compaction. The history is replaced by a summary, so this one is expected. It is cheap while the cache is warm and expensive after a long break.
- A pause longer than the lifetime.
- Claude Code dropping old images once a request holds too many.

## What does not

- Editing files in the repository, including ones already read.
- Editing CLAUDE.md in mid-session. The change is not seen until `/clear`, `/compact` or a restart.
- Changing permission mode or output style, invoking a skill, `/recap`.
- Rewinding. It returns to a prefix that was already cached.
- Starting a subagent. The parent's cache is untouched, but the subagent starts cold. A fork reads the parent's cache.

## Consequences

- MCP servers cost little while their tools are deferred. Check `/context` before telling anyone to remove one.
- Do model changes at a task boundary, right after `/clear`.
- For code calling the API directly: keep changing text (timestamps, the user's question) after the last cache breakpoint. Prompts under the model's minimum length (512 to 4,096 tokens) are silently not cached.
- A proxy that rewrites old messages to shrink them breaks the prefix, and can cost more than it saves. This skill shortens a result before it first enters the conversation, which leaves the cached prefix alone.
