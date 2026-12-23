# Closer to the ideal customer: a guide for the user's AI agent

You are the AI agent that runs Leadvark for somebody: Claude Code, Codex or any other. This file is your job after the
setup, and part of it: **bring the list closer and closer to the user's ideal customer, and find as many of those as the
area holds.** Two numbers say how it is going:

- **Matching leads a day**: how many of the new leads are businesses the user really wants. This one goes up.
- **Share that matches**: of the leads looked at, how many match. This one does not go down while the first goes up.

Leadvark has no idea what a good customer is for this user. You and the user do. Nothing about any trade is built in, on
purpose: "takes group bookings" matters to one seller and means nothing to the next. So this guide has no list of
ready-made checks. It says how to make the right ones.

**The rules in [CLAUDE.md](../CLAUDE.md) hold here too**: the user says yes before a setting changes and before anything can
cost money, only Leadvark's own commands, and never a row changed by hand.

## 1. Write the ideal customer down first

Do this in onboarding (stage 1), or now if it was never done. Ask at most three questions at a time:

1. "Think of your best customer, or the one you would love to have. What kind of place is it? How big? Who decides there?"
2. "What could you have noticed about them, before they bought, that showed they needed you?"
3. "Which businesses in the same trade are a waste of a call for you, and why?"

If they have customers already, ask for three to five names. Look at how Google files those (their type, how many reviews,
chain or not) and what their websites say. Real customers beat a description.

Save it as `data\ideal-customer.md`. That folder is private (git never uploads it) and moves along with an update, so you, or
the next agent, can go on from it. Keep these five parts:

| Part | What goes in |
|---|---|
| **Who** | Two or three sentences in the user's own words. Copy them into `offer.buyers`: the business check uses them word for word. |
| **Not** | The kinds inside the trade that they do not want, named plainly: "yoga studios", "bed and breakfasts". Copy into `offer.not_buyers`. |
| **What shows it** | Each thing that makes a business a match, and **where Leadvark could see it**: the Google listing, the website, the reviews, the opening hours. |
| **What cannot be seen** | Turnover, staff, who their supplier is. Write it down and leave it out of the checks. A question whose answer is not in the text gets a guess. |
| **Log** | One line for every change: the date, what changed, the two numbers before and after, and that the user said yes. |

## 2. Use the cheapest tool that settles it

Go down this list and stop at the first one that can answer the question:

1. **A search setting.** The right kinds of business in the right places: `categories`, `area`.
2. **A free rule** (`leads`): number of reviews, phone, chains, words in the name, Google types. "Too big for me" or "a
   tourist place" is often just `max_reviews`: look at how many reviews the ones they like have. `skip_name_words` is for a
   word that many names share. One business's own name in it removes that one business and teaches Leadvark nothing.
3. **A free word check** (`signals.website.checks`): when the word alone settles it. On 40 gym websites, every one of the 8
   that had the word "showers", "changing rooms" or "lockers" really had them. Nothing to ask an AI there.
4. **A built-in AI check** (`checks`): the next section.
5. **An AI check of your own** (`checks.own`): when it takes reading. On the same 40 websites, 20 had a word like "book" or
   "app", and only about half of those let a customer book online. A word rule would be wrong for the other half.
6. **The review signal** (`signals.review_complaints`): what customers complain about. Better `levels` and `keywords` do more
   there than another check (ONBOARDING.md, stage 4).

## 3. The four built-in checks

They work for every trade, because they use the user's own words. Each is off until the user says yes. They need Jev:
an OpenRouter key ([openrouter-key.md](../onboarding/openrouter-key.md)) and a monthly limit (`budgets.jev_monthly_usd`).

| `checks.` | It asks | What it does | When to suggest it |
|---|---|---|---|
| `business` | Is this one of the kinds the user wants, or a big chain, a public body, another kind, or one from `not_buyers`? | Leaves out the misfits **before** their websites are read, and the next place takes the seat | Nearly always. This is the ideal customer, asked about every place |
| `category` | Which of the user's categories is it really? | Corrects the *Category* column | Two categories or more |
| `website` | Whose website is it: its own, a chain's, a directory's, another business's? | Lets a wrong website go and brings back a right one the rules doubted | When emails or website signals matter |
| `email` | Whose address is it: its own, the head office's, the web designer's? | Picks the business's own address, or says in *Email Source* what it is | When they write emails |

Together the four cost about 8 cents per 1,000 leads. What each got right and wrong on real businesses is in
[DECISIONS.md](DECISIONS.md), part 6. When Jev cannot answer, the plain rules decide, as if the checks were off.

## 4. A check of your own

A check is **data in `settings.json`, never code**, so an update of Leadvark cannot break it. This one is for somebody who sells
booking software to gyms:

```json
"checks": {
  "own": [
    {
      "name": "Takes bookings online",
      "on": false,
      "looks_at": "website",
      "words": ["book", "app", "reserve"],
      "question": "Decide whether customers of this place can book a class or a session online.",
      "answers": {
        "no": "Nothing here shows a way to book online; people call, write, fill in a contact form or walk in. Not when the text shows a booking button, a booking page or a booking app.",
        "yes": "Customers can book a class or a session online or in an app, at a time they choose. Not when they can only send a message, ask for information or call."
      },
      "do": {"yes": "leave_out"},
      "sure": 0.7
    }
  ]
}
```

Tried on 40 real gyms: 22 websites had one of the words, and Jev agreed with Claude's own reading of them on 13 of the 13 that
were clear-cut.

| Field | Meaning |
|---|---|
| `name` | Short. The user reads it in their list: "Takes bookings online: yes (AI check)". |
| `on` | `false` while you try it. The daily run uses only checks that are on. |
| `looks_at` | `listing`: name, address, Google types, website address, rating and number of reviews. `website`: the same, plus the website's text and where its links and buttons lead. |
| `words` | Only for `website`. Jev sees the passages around these words, and the links and buttons with one of them in their name or address ("Reservas" leads to widget.thefork.com). A site with none of them is not asked. The booking or shop services of the trade are good words too: `thefork`, `opentable`, `calendly`. Without `words` Jev sees the start of the site (1,500 characters) and no links. |
| `question` | One thing to decide. |
| `answers` | 2 to 20 answers, each with a sentence that says when it fits. |
| `do` | What an answer does. `sign`: counts as a signal and shows in *Website Signals*. `note`: shows in *Flags*, counts for nothing. `leave_out`: the business does not reach the list. An answer without a `do` does nothing. |
| `sure` | How sure Jev must be, from 0 to 1, before the answer counts. |

### How to write one that works

These come from about 1,000 real businesses, web pages and emails that Claude sorted one by one, and then compared with
Jev's answers:

- **One question, one thing.** "Is it independent and does it have a pool?" is two checks.
- **Every answer is one plain sentence and ends with "Not when...".** Name the answer it gets mixed up with. This does more
  than any other change of wording.
- **Name the near misses as answers of their own.** Jev must pick one of your answers. With only "yes" and "no", everything
  in between is forced into one of them.
- **Put the answer that changes nothing first.** Jev leans a little to the first one, so a doubtful case then stays as it was.
- **Describe what the text would show**, not what you conclude. "The text names a booking button" works. "They are modern" does
  not.
- **Ask in English, about text in any language.** Put `words` in the language of the websites, and the English ones too.
  A word matches where a word starts: `book` finds "booking" and never "facebook".
- **Less text is better.** Use `words` whenever the answer stands near a word. Long pages are mostly menus, and Jev gets less
  sure with them.
- **Do not ask Jev to count, compare numbers or remember facts.** "More than 200 reviews" is a rule. "Is this a chain?" is fine.
- **An empty answer is an answer.** "Not shown" on the website does not mean "no". Never leave a business out because its
  website is silent about something.
- **No questions about people**: not the owner's origin, religion, age, health or family. Only about the business.

## 5. Try it before you use it

```
.venv\Scripts\python.exe -m leadvark try-check "Takes bookings online"
```

It asks about 30 businesses Leadvark already found in the user's own area (a dry run finds some), and writes nothing to the
list. **No check gets `leave_out` before this was done**, however good it reads: what it takes out, nobody sees again.
`leadvark check` names the checks that were never tried. Then:

1. **Open `data\checks\<name>.json` and fill in `should_be` for each one yourself, from the website, before you look at Jev's
   answers.** After you have seen them you will agree with them. Use `either` for one that could go both ways. Show the user
   the ones you doubt: they know best who a customer is. If your program asks the user before it opens web pages, say first
   why you need them. If you may not open any, `data\checks\<name>-websites.json` has the text and the links that Leadvark
   read; then tell the user that you compared with that and not with the websites themselves.
2. **Run the same command again.** It asks about the same businesses, and says where Jev and you differ, and what each value of
   `sure` would have done.
3. **Read the ones it got wrong and fix the wording**, usually a "Not when...". Change one thing, run it again, compare. On 30
   businesses a difference of one or two is chance, so stop when a change no longer moves more than that.
4. **Then try new ones: `--fresh`.** Your wording was fitted to the first 30. If it does much worse on the next 30, it
   learned those and not the question.
5. **Choose `sure`.** For `leave_out` take the lowest value where nothing the user wants is lost: the user never sees a
   good lead that was left out, while a bad one costs a glance. For `sign` and `note`, 0.7 is a good start.

`leadvark try-check business` does the same for the built-in business check, with the user's own `buyers` and `not_buyers`.

**Start as a `note`, end as `leave_out`.** Let a new check run a week as a note. When the user has seen the notes and agrees
with them, ask whether those businesses should stay out from now on.

## 6. Find more of them

A list with only good leads is half the job. The other half is not missing any. In this order:

1. **What do the rules turn away?** `not_candidates_by_reason` in the newest `data\runs\*.json` counts it. Then look inside:

   ```
   .venv\Scripts\python.exe -m leadvark try-check business --left-out
   ```

   It asks the ideal-customer question about businesses that were **left out**, and names the reason beside each. In one test,
   6 of 25 came back as a fit: three had no phone number on Google, two had too few reviews, and one, a yoga studio, was
   filed as a university. The other 19 looked like branches of big chains, rightly out. When a rule turns away many that
   fit, say so with the numbers and suggest a looser one: a lower `min_reviews`, a type out of `skip_types`, a word out of
   `skip_name_words`.
2. **What else do good customers call themselves?** Look at how Google files the ones the user liked most, and try the neighbours
   with the `try-category` command (ONBOARDING.md, stage 7): somebody who sells to gyms may also want climbing halls, boxing
   clubs and dance schools.
3. **Where else are they?** When the report says that few squares are open, or a category has run dry, suggest the next town.
4. **A bigger number a day.** Only when the share that matches is good. First `leadvark estimate --leads-per-day 100` (any
   number), so that they see the cost.

A check that leaves businesses out does not make the list shorter: the run looks further until it has the number asked for. It
does use up the area faster, so watch the squares left. (A check that reads the **website** has room to replace as many as it
keeps. If it leaves out more than half, the run comes up short and says so; put that question on the `listing` if it can be
answered there.)

## 7. Every week, with the user

1. Ask: "Which of this week's leads were right for you, which were not, and what gave it away?" Their answer is the truth, not
   Jev's and not yours.
2. Count the two numbers and write them in the log.
3. **For the wrong ones**, find what they have in common that Leadvark could have seen. Then section 2, from the top. Do not
   block their names one by one: "too big", "part of a group" and "already books online" each need a rule or a check that
   also catches the next one.
4. **For the best ones**, find what they have in common, and look for more of the same: section 6.
5. Look at who was left out: `left_out_by_ai` in the run records has every name and reason. Read ten. If one of them was a good
   customer, raise `sure` or fix the wording first. Nothing matters more.
6. Suggest **one** change, with its reason and its cost, and wait for the yes. Two changes in one week and you cannot tell which
   one helped.
7. **Change first, run after.** "Find me more like these" is no reason to run at once: the same settings bring the same mix.
   After the next runs compare the numbers. No better: take it out again and write that down, so nobody tries it twice.

A changed question gives the businesses it had left out a new chance by itself. Businesses already in the user's list stay there.

## 8. What it costs

A check costs about 2 to 4 cents per 1,000 businesses, and it stops at `budgets.jev_monthly_usd`. When that is used up the rules
decide alone until the next month, and the report says so. `leadvark estimate` shows the monthly cost of the checks that are on.
Say the number, and get a yes, before you switch one on or raise the limit.
