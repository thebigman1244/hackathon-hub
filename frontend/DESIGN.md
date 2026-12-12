# Hackathon Hub dashboard

The project objective, next actions and the four operators' connection signals share the overview. Keep assignment, file grants and human review distinct. A team's MCP contact, running turn and manual operator report describe different events.

- Light surfaces use white on #f3f6fa, text #192638, secondary text #4d6076, action blue #1554b2 and amber #904109 for attention. The dark palette uses #101822 behind #192433, with lighter action and focus colors. Use the theme variables throughout.
- Use the system UI family for compact forms and human text. Reserve monospace for timestamps, machine identifiers and commands. The spacing scale follows 4, 8, 12, 16, 24, 32 and 48 pixels.
- Wide screens keep navigation beside aligned project records. Narrow screens move navigation above the content and allow horizontal scrolling within navigation. Task lanes wrap. Prefer explicit statuses, native controls, clear focus, preserved input and immediate feedback.
- Each screen reads the same authenticated project. Preserve deep links and show stale or failed reads. Reserve success for confirmed responses. Do not animate activity or infer a connected agent from configuration.
- Browser, touch, keyboard, contrast and responsive checks are pending. Follow DEFERRED_CHECKS.md before release.
