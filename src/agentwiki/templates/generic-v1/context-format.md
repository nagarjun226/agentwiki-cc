# Context Format — generic-v1

The SessionStart hook outputs a context block for each active wiki using this format.

## Normal Mode (weight-ranked)

```
━━━ AgentWiki: {{wiki_name}} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Task hint: {{git_branch}}

★ HIGH   overview.md                                    (weight: 0.88)
★ HIGH   concepts/core-model.md                         (weight: 0.72)
  MED    how-to/onboarding.md                           (weight: 0.45)
  LOW    reference/config-values.md                     (weight: 0.18)

→ PATH  core-model → onboarding                        (weight: 0.75)

agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

## Cold-Start Mode

```
━━━ AgentWiki: {{wiki_name}} (cold-start) ━━━━━━━━━━━━━━━━━
  {{page_count}} pages indexed. Access pattern learning starts after a few sessions.
  [overview] overview.md
  [concept] concepts/core-model.md · concepts/personas.md
agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```
