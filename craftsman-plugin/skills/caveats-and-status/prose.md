# Prose rules

For any text a person will read: docs, changelogs, PR bodies, status reports, and the words inside
a product (labels, empty states, errors, onboarding, generated content). The project's own voice or
style guide wins where it says something different.

## Say the thing
- Lead with the point. Cut throat-clearing openers ("Here's the thing", "It's worth noting that") and meta-commentary ("The key point is", "This matters because").
- Prefer the concrete detail: a command, a number, a file path, a named function. If a sentence has no checkable detail, cut it.
- State the claim. Don't frame it as a contrast with something nobody said ("This isn't just X, it's Y").
- Name the source or drop the claim. No weasel attribution ("it is widely considered", "best practice says").
- No importance puffery ("a key part of", "plays a vital role") and no trailing "-ing" clauses that add significance without content ("..., ensuring reliability").
- Use plain verbs: "is" and "has" over "serves as" and "boasts". Drop intensifiers ("truly", "significantly") unless a number backs them.

## Keep the shape honest
- No colon reveals or teaser headings ("The result: ..."). Colons introduce lists, labels and quotes. Headings name what the section contains.
- Use as many list items as there are things. Don't pad to three by reflex.
- Pick one term for a thing and keep it. Switching synonyms makes the reader wonder whether they mean different things.
- No dramatic one-line paragraphs, no fake-profound closing line, and no recap of what the reader just read.
- Bold at most the few words a scanning reader needs. Bold on every line marks nothing.
- One em dash is punctuation; one in every paragraph is a tic. Use a comma, a colon or a full stop.

## Words inside a product
- Say what happened and what to do next, in the user's terms. No "Oops!", no exclamation marks for ordinary events, no emoji as decoration.
- A button names its action ("Delete course"), not a mood ("Let's go").
- Never show a raw exception, stack trace, enum name or internal id as the message. Offer details behind a control if they help support.
- Look for errors printed directly (`$error`, `error.toString()`, `e.message`). Send them through one function that returns a plain sentence and logs the original; a database or library message is not a plain sentence.
- No invented specifics: placeholder people, testimonials, or numbers nobody measured.

## Text a model writes for users
This kind of slop can start in the prompt, so review the prompt as well as the output.
- A required device becomes a template. "Every chapter must have an analogy and end with a tip" makes every chapter read alike. Say when a device helps and let the content decide.
- A prompt teaches by its own style: one full of em dashes and bold labels tends to get them back.
- Ask only for markup the screen renders. Asking for `**bold**` when the view shows plain text puts asterisks in front of readers. Before adding a renderer or a stripper, count which markup the stored text really has, and test the look-alikes: `**kwargs`, `a ** 2`, `SELECT *`.
- Check in code what code can check: leftover markup or JSON, text cut off mid-sentence, a heading repeated as the first line. Don't leave those to a model judge. Run the check over real stored output first: it should catch the broken items and stay silent on good ones.

A rule here flags a habit, not a word. One deliberate use is fine; the same move in every paragraph
is the problem.
