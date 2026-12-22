# Test fixtures

Small made-up pages and API answers. Each keeps the *structure* of a real failure a lead miner meets, with every
name, number and address invented. UK numbers use Ofcom's drama range (0161 496 0xxx), which is never
given to a real line. Domains end in `.example`, which can never be registered.

| File | The real failure it stands for |
|---|---|
| `site_font_licence.html` | A web font's licence comment carried the font maker's address; two unrelated shops got it as their email. |
| `site_isp_notice.html` | An internet provider swapped a plain-http page for its own notice page; it was saved as nine shops' website. |
| `site_other_business.html` | Google listed a same-named business in another city as the website; its phone and email went into the row. |
| `site_takeover.html` | An expired shop domain was bought and filled with gambling pages; the casino's address became the email. |
| `site_good_home.html` + `site_good_contact.html` | A normal small-business site: the email is on the contact page, a builder's Facebook link sits in the footer. |
| `site_viewport_by_script.html` | A salon's theme adds the mobile tag with a script; the downloaded page has none, yet phones show the site fine, so "no mobile layout" would be wrong. |
| `site_no_mobile.html` | An old fixed-width page with no mobile tag at all: the case "no mobile layout" is for. |
| `site_placeholder.html` | A website template's sample address ("john@doe.com") left on a live page. |
| `places_text_search.json` | The shape of a Places API (New) Text Search answer with the review-carrying field mask. |
