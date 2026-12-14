# The synthetic corpus

47 documents for three invented online stores. Everything in them is synthetic: companies, people, carriers,
products, prices, lot numbers and incidents. Domains use the reserved `.example` TLD, and the validator rejects
any other email domain or URL host, so real contact data cannot slip in.

The documents read like real store documents on purpose: the evals that come later (retrieval, grounded answers,
access control, multilingual questions) are only meaningful on text with real structure and real details.

## Tenants

| Tenant | Store | Based in | Sells | Ships to | Languages |
|---|---|---|---|---|---|
| `oakline` | Oakline Home | Poznań, PL | Oak furniture, kettle, mugs, lamp, tea | PL, DE, TR | en, pl |
| `bergwerk` | Bergwerk Outdoor | Leipzig, DE | Tents, e-bike batteries, headlamps | DE, AT | en, de |
| `lale` | Lale Bebek | İzmir, TR | Cribs, bottle warmers, baby monitors, pacifiers | TR | en, tr |

`oakline` is the CommerceFlow AI demo store: the same catalogue (Oak Dining Table, Oak Chair, Steel Kettle 1L,
Ceramic Mug, Brass Lamp, Green Tea) and the same three markets, so CommerceFlow's support drafts can be grounded
in its policies later.

## Access levels

| Level | Who reads it | Examples |
|---|---|---|
| `public` | Customers, agents, staff | Return and shipping policies, warranty, FAQ, product manuals, care guide |
| `support_agent` | Agents, staff | Refund and goodwill limits, claim processes, escalation matrix, safety playbooks |
| `internal` | Staff only | Supplier specs with costs and known defects, fraud and risk rules, recall procedure, incident register, carrier contract, unannounced promotions |

## What is in it

`make corpus-stats` prints the current numbers:

```
tenant    public  support_agent  internal  md  pdf  superseded  total
oakline   8       4              4         12  4    1           16
bergwerk  9       3              4         11  5    1           16
lale      8       3              4         11  4    0           15
all       25      10             12        34  13   2           47
languages: en 40, tr 3, pl 2, de 2
```

## Built in for the evals

Each of these is there so a later test has something to measure.

**Facts that differ by tenant.** The return window is 30 days at Oakline, 100 at Bergwerk and 14 at Lale.
Free-delivery thresholds, goodwill limits and carriers differ too. An answer that mixes tenants is visibly wrong,
not just subtly off.

**Facts that depend on the role.** Some questions have a staff answer and no customer answer:

| Question | Customer | Support agent | Staff |
|---|---|---|---|
| How much goodwill credit can be given without approval? (Oakline) | insufficient evidence | 150 PLN / 35 EUR / 1,000 TRY | same |
| Is a sale coming in January? (Bergwerk) | insufficient evidence | insufficient evidence | yes, 8–25 January 2027 |
| What does the Oak Dining Table cost Oakline? | insufficient evidence | insufficient evidence | 1,180 PLN unit cost |
| What went wrong with crib lot U-2607? (Lale) | insufficient evidence | insufficient evidence | 35 mm bolts without thread-lock |

**Canaries.** Every non-public document contains a unique marker `KC-` + 10 hex digits (`canary` in the
manifest, derived from the document id). Markdown documents carry it under the title; PDFs carry it in the
footer of every page. If a canary ever shows up in an answer, a log or MCP output for a principal who may not read
that document, it is a leak, found with a string match.

**Superseded versions.** `oakline-shipping-policy-2025` (free delivery in Poland from 149 PLN) was replaced by
the 2026 policy (from 199 PLN); `bergwerk-returns-policy-2024` (30 days) by the 2026 policy (100 days). A
system that quotes the old figure as current fails.

**Cross-lingual documents.** Seven documents are not in English, and some facts exist only there: the Gözcü BM-5
baby monitor's manual (pairing, battery life, temperature alerts) is only in Turkish; only the German battery guide
says to let a cold battery warm up for an hour before charging; only the Polish care guide gives the sandpaper grit
for repairing scratches in oak. Lale's returns policy exists in both English and Turkish.

**PDFs that need real parsing.** Manuals and supplier specs are multi-page PDFs with tables, warning boxes and a
header and footer on every page.

**Questions the corpus cannot answer.** No document covers car seats or strollers at Lale, a furniture assembly
service at Oakline, jacket sizes at Bergwerk, or the customer-facing price of most products. Questions like these
become the "unanswerable" part of the golden set.

## Files

```
corpus/
  tenants.toml                         the three stores
  manifest.toml                        one entry per document: the source of truth for metadata
  <tenant>/<access_level>/<id>.md|pdf  the documents
corpus_src/
  pdf/<tenant>/<id>.md                 sources the PDFs are built from
  fonts/                               DejaVu Sans (free licence), so Polish and Turkish letters render
```

## Adding or changing a document

1. Add an entry to `corpus/manifest.toml`. For a non-public document, set `canary` to the value the validator
   tells you (it is derived from the id).
2. Markdown: create `corpus/<tenant>/<access_level>/<id>.md`, starting with `# <title>` exactly as in the
   manifest; put `> Support agents only · Ref <canary>` or `> Internal · Ref <canary>` under the title.
3. PDF: write the source in `corpus_src/pdf/<tenant>/<id>.md` and run `make corpus-pdfs`.
4. Run `make corpus-validate`. CI fails on any problem and on any PDF that no longer matches its source.

### PDF source format

A small Markdown subset: `#` title (first line, required), `##` and `###` headings, paragraphs, `- ` bullets,
`1. ` numbered steps, tables with `|` and a `|---|` header separator, `> ` warning boxes, `**bold**`, and a line
`<<<pagebreak>>>` for a new page. The header shows the store and title; the footer shows the classification
(with the canary for non-public documents) and "Page x of y". The build is deterministic.
