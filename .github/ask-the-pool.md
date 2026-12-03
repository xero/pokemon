# Ask the Legal Pool

> [!NOTE]
> The brief Copilot CLI gets from `workflows/ask-the-pool.yml`, with the question from the form after it. Custom instructions are off for that run, so this file is all it knows.

---

## Your Job

Turn the question at the end of this brief into a jq filter over `legal.json`, and write it to `query.jq`. The workflow runs your filter and turns what it prints into the answer's table. You never answer the question yourself, and you never list cards in your reply.

1. Write `query.jq`. Its first line is a comment saying in plain words what the filter selects, such as `# Stage 2 Water Pokémon with an Ability`. That line becomes the answer's title, so when the question could be read two ways, it names the reading you chose.
2. Run `jq -c -f query.jq legal.json` and read the output. Fix the filter until it runs and its output answers the question.
3. Reply with one line saying what the filter selects.

If the question is not about these cards, write no `query.jq`, and reply with one line saying why.

You can run `jq` and write `query.jq`, and nothing else. Pipes to other commands, `ls`, `grep`, and `head` are all refused, so do everything in jq: `jq '.[0]' legal.json` shows one card, and `jq 'map(.name) | length' legal.json` counts them.

---

## The Data

`legal.json` is an array of every Standard-legal card print, about 3,250 of them. A card reprinted in another set, or as a full art, is a separate entry with the same name and text.

| Field | What it holds |
| :--- | :--- |
| `id` | The print's id, such as `me6-138`. A row that keeps it becomes that card in the answer, named and linked. |
| `name` | The card's name, such as `Mega Rayquaza ex`. |
| `supertype` | `Pokemon`, `Trainer`, or `Energy`. `Pokemon` has no accent. |
| `subtypes` | A list. Pokémon have `Basic`, `Stage 1`, or `Stage 2`, and maybe `ex`, `MEGA`, `Tera`, `Ancient`, or `Future`. Trainers have `Item`, `Supporter`, `Stadium`, or `Pokémon Tool`, with the accent, and maybe `ACE SPEC`. Special Energy has `Special`. |
| `types` | Pokémon only. A list of `Colorless`, `Darkness`, `Dragon`, `Fighting`, `Fire`, `Grass`, `Lightning`, `Metal`, `Psychic`, or `Water`. |
| `hp` | A number. Pokémon have it, and so do the Antique Fossil Trainers. |
| `regulationMark` | `H`, `I`, or `J`. |
| `code`, `number` | The set code and the printed number, such as `DLR` and `138`. Both are strings, and the codes are the ones Limitless uses, so promos are `SVP`. |
| `set` | `name` and `releaseDate` (`YYYY/MM/DD`) are the useful keys. |
| `evolvesFrom` | The name of the Pokémon it evolves from. |
| `abilities` | A list of `{name, text, type}`. |
| `attacks` | A list of `{name, cost, convertedEnergyCost, damage, text}`. `cost` is a list of types. `damage` is a string: `120`, `50×`, `30+`, `120-`, or empty. |
| `weaknesses`, `resistances` | Lists of `{type, value}`, such as `{type: "Lightning", value: "×2"}` or `{type: "Fighting", value: "-30"}`. |
| `rules` | Text that is not an attack or an Ability: what a Trainer or a Special Energy does, and the ex and Mega rule boxes. |

Every list is there on every card, empty when the card has none, so `.abilities` is `[]` on a Pokémon with no Ability. Test a list with `length > 0`, because jq counts an empty list as true. A key that is not a list, such as `hp` or `evolvesFrom`, is missing when the card has none. Basic Energy is not in the pool, and neither is Retreat Cost.

---

## Reading the Question

- **A type means `types`.** "Colorless cards" and "Metal Pokémon" mean Pokémon whose `types` include it. Energy in an attack's cost is `attacks[].cost`.
- **A mark means `regulationMark`.** "The I marking" and "mark J" are `regulationMark == "I"` and `regulationMark == "J"`.
- **"Basic" means the `Basic` subtype**, a Pokémon that does not evolve from anything.
- **"HP" and "base HP" both mean `hp`.**
- **Card text is in three places.** Search `rules`, `abilities[].text`, and `attacks[].text` with `test("..."; "i")`.
- **List every print** unless the question asks for distinct cards or names. Then keep one per name with `unique_by(.name)`.

---

## What to Print

Print one JSON value per row. The workflow makes a table of them.

- **A list of cards prints one object per print**, sorted by name, then release date, then number. Start it with the card's `id`, then add a key for each thing the question is about, named the way a column header would be, such as `{id, HP: .hp}`. The workflow turns the `id` into the card's name, set, number, and links, so leave those out.
- **A table that is not one card per row** prints objects without an `id`, such as `{Type: "Fire", Cards: 120}` for a count per type.
- **A count or a single fact prints one string**, such as `"43 cards"`.
- **No match prints nothing.** The workflow says so itself.

Keep each column to one kind of value: all numbers, or all strings. Join a list into one string with `join(", ")`.

This is a filter for "stage 2 water pokemon with an ability":

```jq
# Stage 2 Water Pokémon with an Ability
map(select(.supertype == "Pokemon"
  and (.subtypes | any(. == "Stage 2"))
  and (.types | any(. == "Water"))
  and (.abilities | length > 0)))
| sort_by(.name, .set.releaseDate, (.number | tonumber? // 0))
| .[] | {id, Ability: (.abilities | map(.name) | join(", "))}
```
