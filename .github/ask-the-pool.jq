# Renders what the question's filter printed, one JSON value per input, as the
# job summary's markdown. A row holding a card's id becomes that card, named and
# linked, with the row's other keys as columns. Any other object is a plain
# table row, and anything else is a line of text.
#
#   $pool    legal.json, through --slurpfile
#   $title   the answer's title
#   $filter  query.jq, through --rawfile

def cell: if . == null then "" else tostring end
  | gsub("[\r\n]+"; " ") | gsub("\\|"; "\\|") | gsub("<"; "&lt;");
def link($text; $url): "[\($text | cell)](\($url))";
def row: "| " + join(" | ") + " |";

# Bulbapedia titles a card page "Name (Set Number)" and calls the promos
# "SVP Promo". A search with go=Go opens that page when the title exists and
# falls back to search results when it does not.
def bulbapedia: "https://bulbapedia.bulbagarden.net/w/index.php?title=Special:Search&go=Go&search="
  + ("\(.name) (\(if .code == "SVP" then "SVP Promo" else .set.name end) \(.number))" | @uri);

# A summary holds 1 MiB, and a thousand linked rows is about a quarter of that.
def cap: 1000;

($pool[0] | INDEX(.id)) as $cards
| [inputs] as $rows
| ($rows | map(select(type == "object"))) as $objs
| ($rows | map(select(type != "object") | if type == "string" then . else tojson end)) as $lines
| ($objs | any(has("id"))) as $carded
| reduce ($objs[] | keys_unsorted[] | select(. != "id")) as $k ([]; if index([$k]) then . else . + [$k] end)
| . as $extra
| "### \($title)", "",
  if $rows == [] then "Nothing in the pool matches.", "" else empty end,
  if ($lines | length) == 1 then ($lines[0] | cell), ""
  elif $lines != [] then ($lines[] | "- \(cell)"), "" else empty end,
  if $objs != [] then
    ((if $carded then ["Card", "Set"] else [] end) + $extra + (if $carded then ["Links"] else [] end)
      | map(cell) | row),
    ((if $carded then [":---", ":---"] else [] end)
      + [$extra[] as $k | if all($objs[]; .[$k] | . == null or type == "number") then "---:" else ":---" end]
      + (if $carded then [":---"] else [] end)
      | row),
    ($objs[:cap][] | $cards[.id // ""] as $c
      | (if $carded then
          if $c then [link($c.name; "https://limitlesstcg.com/cards/\($c.code)/\($c.number)"), "\($c.code) \($c.number)"]
          else [(.id | cell), ""] end
        else [] end)
        + [.[$extra[]] | cell]
        + (if $carded then
            [if $c then "\(link("TCGplayer"; "https://prices.pokemontcg.io/tcgplayer/\($c.id)")) · \(link("Bulbapedia"; $c | bulbapedia))" else "" end]
          else [] end)
      | row),
    "",
    if ($objs | length) > cap then "The first \(cap) rows of \($objs | length). Every row is in this step's log.", "" else empty end
  else empty end,
  "<details><summary>The filter</summary>", "", "```jq", ($filter | rtrimstr("\n")), "```", "", "</details>"
