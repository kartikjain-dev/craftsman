# Visual slop checklist

Signs that nobody chose how a screen looks: the framework's or the model's default was left in
place. Read it when building a new screen or restyling one, and when reviewing UI changes. The words
on the screen follow the `caveats-and-status` skill's `prose.md`.

**A sign is a question, not a verdict.** If the project's design system, brand or an owner decision
asks for it, it is a choice and it stays. Otherwise name the default and propose the project's own
token or component. Restyling still needs the owner's agreement ("Modernizing an existing UI").

## Color and surface
- Indigo-to-violet gradients on buttons, headers or backgrounds; gradient-filled headline text.
- "Premium dark mode": near-black page, soft colored glows, neon accents, tinted shadows.
- Translucent blurred cards where nothing meaningful sits behind them.
- Info, success, warning and error boxes in the framework's stock four hues, unrelated to the palette. Color only states that differ, and pair color with text, an icon or a shape change.
- A border and a large soft shadow on the same card. Use one separator.

## Shape and layout
- Every group of content in its own rounded card, or cards inside cards. Try spacing, a hairline or a plain list first.
- A colored bar down the edge of ordinary items. Keep it for real asides, one or two a screen.
- One large radius on everything. Nested corners need an inner radius of outer minus padding.
- Three equal stat tiles or three equal feature columns because three looks complete.
- A phone form stretched onto a desktop, or a stack of filters that pushes the content off the first phone screen.

## Type and icons
- A small uppercase label above every heading that repeats what the heading says.
- Headings barely larger than body text, or a full sentence at display size. A section heading set in the metadata style is smaller than the titles under it.
- An icon in a tinted rounded square beside every row. Keep an icon only if it helps someone find or tell things apart.
- Sparkles, wands and brains to mean "AI". Use the icon for what the action does.
- Emoji as icons.
- One icon for two destinations, or the same icon on every row or chip, where it tells nothing apart.
- Code or aligned figures in a proportional font. Check on each target: a generic `monospace` family can silently fall back.

## Imagery
- Glowing node networks, abstract waves, circuit boards and floating 3D shapes as covers or hero art. Show the subject, or show nothing.
- Every generated picture in the same palette and composition whatever its subject.

## Motion and state
- Every element fading or sliding in on load; pulsing dots with nothing live behind them.
- Badges such as "New" or "AI-powered" on things that are neither new nor changed by it.
- Default framework pages left in place: the 404, the error screen, the empty list.
- Controls that change nothing, or sample data left on a finished screen.
- Words the code does not back: "Recommended" over an unranked list, an error pointing to content that is not on the screen, a disabled button used as a status label. Read what fills the list before trusting its title.
- A failed load drawn like a hint or an empty state, with no way to try again.

## Reporting
Count before judging: search for gradients, shadows, blur, radii, literal colors and icon names, then
look at the rendered screens. Report each finding with its place, the default it came from and the
token or component to use instead. If the UI is clean, say so; do not hunt for a quota.

These are heuristics. They cannot tell whether a person or a model made a screen, so never claim that.

Ideas drawn from [kill-ai-slop](https://github.com/yetone/kill-ai-slop) (Apache-2.0) and
[stop-slop](https://github.com/hardikpandya/stop-slop) (MIT), rewritten for this plugin.
