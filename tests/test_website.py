"""Website reading: each test replays one real past failure on a made-up page (tests/fixtures/README.md)."""
import unittest

from helpers import HomeCase, fake_fetch, fixture

from leadvark import leadnorm, website

BISTRO = {"name": "Harbour Lane Bistro", "phone_intl": "+441614960101", "phone": "0161 496 0101",
          "city": "Manchester", "website": "https://harbourlane.example/"}
COPPER = {"name": "Copper Pot Kitchen", "phone_intl": "+441614960102", "city": "Manchester",
          "website": "https://copperpot.example/"}


class Website(unittest.TestCase):
    def read(self, rec, pages):
        return website.read_site(rec, fetch=fake_fetch(pages), check_mx=False)

    def test_a_profile_page_keeps_its_id(self):
        # "facebook.com/profile.php" without its id leads nowhere.
        html = '<a href="https://www.facebook.com/profile.php?id=100063601234567&amp;ref=footer">Facebook</a>'
        self.assertEqual(website.facebook_page(html), "https://www.facebook.com/profile.php?id=100063601234567")
        self.assertEqual(website.facebook_page('<a href="https://facebook.com/profile.php">f</a>'
                                               '<a href="https://facebook.com/RealPage/?ref=x">f</a>'),
                         "https://www.facebook.com/RealPage")
        listed = website.read_site({"website": "https://www.facebook.com/profile.php?id=42&sk=about"},
                                   fetch=lambda u: (None, ""), check_mx=False)
        self.assertEqual(listed["facebook"], "https://www.facebook.com/profile.php?id=42")

    def test_the_old_facebook_xml_namespace_is_not_a_page(self):
        # xmlns:fb=".../2008/fbml" is an XML namespace, not the page "facebook.com/2008".
        html = ('<html xmlns:fb="http://www.facebook.com/2008/fbml"><body>Copper Pot Kitchen, Manchester. '
                '<a href="https://www.facebook.com/CopperPotKitchen/">Facebook</a></body></html>')
        self.assertEqual(website.facebook_page(html), "https://www.facebook.com/CopperPotKitchen")

    def test_a_refused_site_says_so_and_keeps_its_website(self):
        out = website.read_site(COPPER, fetch=lambda url: (None, "HTTP 403"), check_mx=False)
        self.assertEqual(out["dropped"], "the website refused Leadvark's request (HTTP 403), so it was not read")
        self.assertEqual(out["website"], "https://copperpot.example/")
        self.assertEqual(out["pages"], 0)

    def test_good_site_email_from_contact_page_and_real_facebook_page(self):
        out = self.read(BISTRO, {
            "https://harbourlane.example/": ("https://harbourlane.example/", fixture("site_good_home.html")),
            "https://harbourlane.example/contact-us": ("https://harbourlane.example/contact-us",
                                                       fixture("site_good_contact.html"))})
        self.assertEqual(out["email"], "bookings@harbourlane.example")
        self.assertIn("contact-us", out["email_source"])
        self.assertEqual(out["facebook"], "https://www.facebook.com/HarbourLaneBistro")   # not facebook.com/wix
        self.assertEqual(out["website"], "https://harbourlane.example/")
        self.assertTrue(out["https"])
        self.assertTrue(out["mobile"])

    def test_mobile_tag_added_by_a_script_counts_as_a_mobile_layout(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("https://copperpot.example/",
                                                                fixture("site_viewport_by_script.html"))})
        self.assertEqual(out["pages"], 1)
        self.assertTrue(out["mobile"])

    def test_page_without_any_mobile_tag_has_no_mobile_layout(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("https://copperpot.example/",
                                                                fixture("site_no_mobile.html"))})
        self.assertEqual(out["pages"], 1)
        self.assertIs(out["mobile"], False)

    def test_a_listed_website_that_is_a_file_on_the_pc_is_never_read(self):
        rec = dict(COPPER, website="file:///C:/Users/me/gemini-key.txt")
        out = self.read(rec, {})                                         # no page may be fetched at all
        self.assertEqual(out["website"], "")
        self.assertEqual(out["dropped"], "the listed website is not a web address")
        self.assertEqual(out["pages"], 0)

    def test_font_licence_address_is_not_the_business_email(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("https://copperpot.example/",
                                                                fixture("site_font_licence.html"))})
        self.assertEqual(out["email"], "")
        self.assertEqual(out["website"], "https://copperpot.example/")    # the site itself is the business's

    def test_isp_notice_page_from_another_host_is_not_read(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("http://notice.isp.example/redirect",
                                                                fixture("site_isp_notice.html"))})
        self.assertEqual(out["email"], "")
        self.assertIn("another site", out["dropped"])

    def test_same_named_business_elsewhere_is_dropped_with_its_email(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("https://copperpot.example/",
                                                                fixture("site_other_business.html"))})
        self.assertEqual(out["website"], "")
        self.assertEqual(out["email"], "")
        self.assertIn("another business", out["dropped"])

    def test_taken_over_domain_is_dropped(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("https://copperpot.example/",
                                                                fixture("site_takeover.html"))})
        self.assertEqual(out["website"], "")
        self.assertEqual(out["email"], "")
        self.assertIn("gambling", out["dropped"])

    def test_template_placeholder_email_is_ignored(self):
        rec = {"name": "Riverside Noodle Bar", "phone_intl": "+441614960103", "city": "Manchester",
               "website": "https://riverside.example/"}
        out = self.read(rec, {"https://riverside.example/": ("https://riverside.example/",
                                                             fixture("site_placeholder.html"))})
        self.assertEqual(out["email"], "")

    def test_facebook_as_website_moves_to_the_facebook_column(self):
        rec = dict(BISTRO, website="https://www.facebook.com/HarbourLaneBistro?ref=maps")
        out = self.read(rec, {})
        self.assertEqual(out["website"], "")
        self.assertEqual(out["facebook"], "https://www.facebook.com/HarbourLaneBistro")

    def test_directory_page_is_not_a_website(self):
        out = self.read(dict(BISTRO, website="https://www.tripadvisor.co.uk/Restaurant_Review-x"), {})
        self.assertEqual(out["website"], "")
        self.assertIn("directory", out["dropped"])

    def test_site_that_does_not_answer_keeps_the_website(self):
        out = self.read(BISTRO, {})
        self.assertEqual(out["website"], "https://harbourlane.example/")
        self.assertEqual(out["pages"], 0)

    def test_a_no_from_the_address_book_is_believed_only_when_it_knows_outside_names(self):
        w = website
        if w.dns is None:
            self.skipTest("dnspython not installed")
        yes, none, gone, stuck = None, w.dns.resolver.NoAnswer, w.dns.resolver.NXDOMAIN, w.dns.exception.Timeout
        old = w.dns.resolver.resolve
        self.addCleanup(lambda: setattr(w.dns.resolver, "resolve", old))
        for google, mx, a, mail, is_gone in (
                (yes, yes, yes, "ok", False), (yes, none, yes, "ok", False), (yes, none, none, "no mail", False),
                (yes, gone, gone, "no mail", True), (yes, stuck, stuck, "unknown", False),
                (gone, gone, gone, "unknown", False),         # an office that knows its own names only
                (stuck, gone, gone, "unknown", False)):       # a router without a line
            def resolve(name, record, lifetime, google=google, mx=mx, a=a):
                error = google if name == "places.googleapis.com" else mx if record == "MX" else a
                if error:
                    raise error()
            w.dns.resolver.resolve = resolve
            self.assertEqual((w.mx_status("bar.example", {}), w.name_gone("bar.example")), (mail, is_gone),
                             (google, mx, a))

    def test_builder_subdomain_is_the_business_own_site(self):
        rec = dict(BISTRO, website="https://harbourlane.wixsite.com/bistro")
        self.assertEqual(website.directory_kind(rec["website"]), "builder")
        out = self.read(rec, {
            "https://harbourlane.wixsite.com/bistro": ("https://harbourlane.wixsite.com/bistro",
                                                       fixture("site_good_home.html")),
            "https://harbourlane.wixsite.com/contact-us": ("https://harbourlane.wixsite.com/contact-us",
                                                           fixture("site_good_contact.html"))})
        self.assertEqual(out["website"], "https://harbourlane.wixsite.com/bistro")
        self.assertEqual(out["email"], "bookings@harbourlane.example")

    def test_directory_matching_is_by_domain_not_substring(self):
        self.assertEqual(website.directory_kind("https://quickfix.com"), "")       # not x.com
        self.assertEqual(website.directory_kind("https://www.yelp.co.uk/biz/x"), "directory")
        self.assertEqual(website.directory_kind("https://kelp.example"), "")
        self.assertEqual(website.directory_kind("https://m.facebook.com/HarbourLane"), "facebook")

    def test_plain_http_notice_at_the_same_address_keeps_the_website(self):
        out = self.read(COPPER, {"https://copperpot.example/": ("http://copperpot.example/",
                                                                fixture("site_isp_notice.html"))})
        self.assertEqual(out["website"], "https://copperpot.example/")
        self.assertEqual(out["email"], "")
        self.assertIn("plain-http", out["dropped"])

    def test_phone_only_in_a_tel_link_still_proves_the_site(self):
        html = ('<h1>Copper Pot Kitchen</h1><p>Head office: 0113 496 0999</p>'
                '<a href="tel:+441614960102">Call the kitchen</a><a href="mailto:eat@copperpot.example">Email</a>')
        out = self.read(COPPER, {"https://copperpot.example/": ("https://copperpot.example/", html)})
        self.assertEqual(out["website"], "https://copperpot.example/")
        self.assertEqual(out["email"], "eat@copperpot.example")

    def test_obfuscated_email_is_found(self):
        html = "<p>Write to bookings [at] harbourlane [dot] example</p><p>+44 161 496 0101</p>"
        self.assertEqual(website.emails_in(html, "harbourlane.example"), ["bookings@harbourlane.example"])

    def test_a_phone_in_arabic_or_persian_digits_proves_the_site(self):
        rec = {"name": "\u0645\u0631\u0643\u0632", "city": "", "phone_intl": "+971 4 123 4567"}
        for page in ("\u0627\u062a\u0635\u0644 \u0660\u0664 \u0661\u0662\u0663 \u0664\u0665\u0666\u0667",
                     "\u0647\u0627\u062a\u0641 \u06f0\u06f4 \u06f1\u06f2\u06f3 \u06f4\u06f5\u06f6\u06f7"):
            self.assertTrue(website.ownership(page, rec), page)
        self.assertEqual(leadnorm.phone_international("+\u0669\u0667\u0661 4 123 4567"), "+97141234567")

    def test_a_business_with_no_town_is_proved_by_the_users_area(self):
        # A service-area business's own page often shows its main numbers, not the listing's tracking number.
        rec = {"name": "Example Roofing", "city": "", "phone_intl": "+1 647 555 0101", "service_area": True}
        page = "Example Roofing - roof repair in Scarborough. Call 1-877-555-0102 or 416-555-0103."
        self.assertFalse(website.ownership(page, rec))
        self.assertTrue(website.ownership(page, rec, area_towns=["Scarborough"]))
        from leadvark import geo
        self.assertEqual([geo.town_of(n) for n in ("Scarborough, Toronto, ON", "Brisbane City QLD 4000",
                                                   "London SW1A", "Al Olaya, Riyadh", "QLD 4000")],
                         ["Scarborough", "Brisbane City", "London", "Al Olaya", "QLD 4000"])
        rec["city"] = "Ottawa"                    # a business WITH a town is checked against its own town only
        self.assertFalse(website.ownership(page, rec, area_towns=["Scarborough"]))

    def test_a_two_character_japanese_town_proves_the_site(self):
        rec = {"name": "\u5c45\u9152\u5c4b", "city": "\u4eac\u90fd", "phone_intl": "+81 75-123-4567"}
        page = "\u4eac\u90fd\u306e\u5c45\u9152\u5c4b \u4e88\u7d04 075-999-0000"      # another number, its town
        self.assertTrue(website.ownership(page, rec))
        self.assertFalse(website.ownership("\u5927\u962a 06-999-0000", rec))

    def test_a_data_protection_mailbox_is_not_the_business_email(self):
        # rgpd@ (the Spanish GDPR initials) and its cousins are data-protection mailboxes, not sales addresses.
        html = "<p>Privacidad: rgpd@clinic.example, dpo@clinic.example, Datenschutz@clinic.example</p>"
        self.assertEqual(website.emails_in(html, "clinic.example"), [])
        self.assertEqual(website.emails_in(html + "<p>citas: info@clinic.example</p>", "clinic.example"),
                         ["info@clinic.example"])

    def test_the_reason_a_site_was_not_read_matches_the_error(self):
        # Not "refused (HTTP 522)" for a site whose server is down.
        self.assertIn("refused Leadvark's request (HTTP 403)", website._refusal_text("HTTP 403"))
        self.assertIn("shows no page (HTTP 404)", website._refusal_text("HTTP 404"))
        self.assertIn("server failed (HTTP 522): the site may be down", website._refusal_text("HTTP 522"))
        self.assertIn("answered with an error (HTTP 418)", website._refusal_text("HTTP 418"))
        out = website.read_site({"website": "https://down.example/"}, fetch=lambda u: (None, "HTTP 503"),
                                check_mx=False)
        self.assertEqual(out["dropped"], "the website's server failed (HTTP 503): the site may be down, so it was not read")


class OpeningHoursAreNotPhones(unittest.TestCase):
    def test_hours_are_left_out_and_real_numbers_kept(self):
        cases = {"Open 09.00 - 17.00": set(), "Mo-Fr 9:00-17:30 Uhr": set(), "9h00 - 18h": set(),
                 "Öffnungszeiten 08:00 bis 18:00": set(), "Call 0161 496 0101 8am-6pm": {"14960101"},
                 "Tel. 01.23.45.67.89": {"23456789"}, "Ouvert 9h-18h, tél 04 72 00 00 00": {"72000000"},
                 "Phone (555) 010-0199, open 7 am to 9 pm": {"50100199"}}
        for text, want in cases.items():
            self.assertEqual(website.page_numbers(text), want, text)

    def test_a_site_that_shows_only_its_hours_is_not_taken_for_another_business(self):
        rec = {"name": "Harbour Lane Bistro", "phone_intl": "+441614960101", "city": ""}
        page = "Harbour Lane Bistro. Open daily 09.00 - 17.00."
        self.assertIsNot(website.ownership(page, rec), False)          # before: the hours read as a phone = dropped


class ThePhoneBesideAWord(unittest.TestCase):
    def test_the_businesss_own_number_is_found_although_a_word_after_it_looks_like_a_time(self):
        for text, phone in (("Telefon 089 12 34 56 78 am Montag", "+49 89 12345678"),
                            ("Chiamaci 22 33 44 55 h24", "+39 02 22334455"),
                            ("Tel. 01 23 45 67 89 h", "+33 1 23 45 67 89")):
            self.assertIs(website.ownership(text, {"phone_intl": phone, "city": "Nowhere"}), True, text)
        # Another business's number is still another business's number.
        self.assertIs(website.ownership("Tel 0161 496 0999 8am", {"phone_intl": "+441614960101", "city": "Leeds"}),
                      False)


class SaysNothingFalse(unittest.TestCase):
    """Found with real businesses: each of these wrote something untrue about one of them."""

    def test_a_viewport_tag_without_quotes_is_a_mobile_layout(self):
        self.assertTrue(website.has_mobile_layout('<meta name=viewport content="width=device-width">'))
        self.assertTrue(website.has_mobile_layout("<meta content=x name=viewport>"))
        self.assertFalse(website.has_mobile_layout("<p>Our viewport over the harbour</p>"))

    def test_a_phone_next_to_other_digits_is_still_the_businesss_phone(self):
        rec = {"name": "Harbour Dental", "phone_intl": "+16145550100", "city": "Columbus"}
        for text in ("Call 614-555-0100 2699 East Main Street", "6145550100 6145550100", "(614) 555-0100",
                     "Tel 614.555.0100 10 am"):
            self.assertIs(website.ownership(text, rec), True, text)
        for text in ("Call 614-555-0199 2699 East Main Street", "Order 61455501007 from us, 0207 946 0000"):
            self.assertIs(website.ownership(text, rec), False, text)

    def test_a_site_that_moved_and_shows_the_phone_is_read(self):
        page = ("<title>Harbour Dental</title><p>614-555-0100 2699 East Main Street</p>"
                "<a href='mailto:smile@harbourdental.example'>mail</a>")
        out = website.read_site({"name": "Harbour Dental", "website": "https://harbourdental.test/", "city": "Columbus",
                                 "phone_intl": "+16145550100"},
                                fetch=lambda u: ("https://www.harbourdental.example/", page), check_mx=False)
        self.assertEqual((out["email"], out["dropped"]), ("smile@harbourdental.example", ""))


class SharedSites(unittest.TestCase):
    """Listing sites and builders learned from the places found."""

    def tearDown(self):
        website.LEARNED_SHARED.clear()

    @staticmethod
    def places(*pairs):
        return {"p%d" % i: {"name": n, "website": w} for i, (n, w) in enumerate(pairs)}

    def test_one_host_with_paths_is_a_directory_and_subdomains_are_a_builder(self):
        learned = website.learn_shared_sites(self.places(
            ("Izakaya Tora", "https://www.portal.example/str1/"), ("Sakaba Mori", "https://www.portal.example/str2/"),
            ("Kushi Hana", "https://portal.example/str3/"), ("Bar Kumo", "https://kumo.shops.example/"),
            ("Tei Sora", "https://sora.shops.example/"), ("Yakitori Ume", "https://ume.shops.example/"),
            ("Own Place", "https://ownplace.example/")))
        self.assertEqual(learned, {"portal.example": "directory", "shops.example": "builder"})
        self.assertEqual(website.directory_kind("https://www.portal.example/str9/"), "directory")
        out = website.read_site({"website": "https://www.portal.example/str1/"}, fetch=lambda u: (None, ""),
                                check_mx=False)
        self.assertEqual((out["website"], out["dropped"]), ("", "the listed website is a directory or social page"))
        self.assertEqual(website.directory_kind("https://ownplace.example/"), "")

    def test_a_chain_is_not_a_shared_site(self):
        # Four branches of one Japanese chain on the chain's own site; their names are in Japanese.
        chain = [("\u3055\u304f\u3089\u4ead %s\u5e97" % b, "https://www.sakura-tei.example/shop/%d"
                  % i) for i, b in enumerate(("\u5343\u65e5\u524d", "\u4eac\u6a4b", "\u9577\u5c45", "\u6885\u7530"))]
        branded = [("Example Fitness Lyon %d" % i, "https://examplefitness.example/club%d" % i) for i in range(3)]
        self.assertEqual(website.learn_shared_sites(self.places(*(chain + branded))), {})

    def test_the_trade_word_does_not_make_a_chain(self):
        # Every name on the portal says "izakaya", as do most places in the area: that is the trade, not a chain.
        others = [("Izakaya Other %d" % i, "https://other%d.example/" % i) for i in range(10)]
        portal = [("Izakaya %s" % n, "https://www.portal.example/%s/" % n) for n in ("tora", "mori", "hana")]
        self.assertEqual(website.learn_shared_sites(self.places(*(others + portal))), {"portal.example": "directory"})

    def test_a_practice_whose_staff_have_their_own_listings_keeps_its_website(self):
        staff = [("Dr. %s" % n, "https://www.harbourdental.example/team/%s/" % n.lower()) for n in ("Vane", "Lowe", "Janik")]
        own = ("Harbour Dental", "https://www.harbourdental.example/")
        for order in (staff + [own], [own] + staff):
            self.assertEqual(website.learn_shared_sites(self.places(*order)), {})
        # Without the practice itself nothing says whose site it is, and a listing site stays one even when one of
        # its businesses carries its name, because that one lists its own page and not the front page.
        self.assertEqual(website.learn_shared_sites(self.places(*staff)), {"harbourdental.example": "directory"})
        portal = [(n, "https://portal.example/%d" % i) for i, n in enumerate(("Tora", "Mori", "Hana", "Portal Bar"))]
        self.assertEqual(website.learn_shared_sites(self.places(*portal)), {"portal.example": "directory"})

    def test_two_businesses_on_one_site_are_left_alone(self):
        self.assertEqual(website.learn_shared_sites(self.places(
            ("Sister Bar", "https://group.example/bar"), ("Sister Cafe", "https://group.example/cafe"))), {})


class SharedSitesFromStore(HomeCase):
    def test_the_database_gives_the_same_answer_as_the_records_in_memory(self):
        from leadvark import db, filters
        others = [("Izakaya Other %d" % i, "https://other%d.example/" % i) for i in range(10)]
        portal = [("Izakaya %s" % n, "https://www.portal.example/%s/" % n) for n in ("tora", "mori", "hana")]
        shops = [(n, "https://%s.shops.example/" % n.split()[-1].lower()) for n in ("Bar Kumo", "Tei Sora", "Yakitori Ume")]
        chain = [("Example Fitness Lyon %d" % i, "https://examplefitness.example/club%d" % i) for i in range(3)]
        practice = [("Harbour Dental", "https://harbourdental.example/")] + [
            ("Dr. %s" % n, "https://harbourdental.example/team/%s" % n.lower()) for n in ("Vane", "Lowe", "Janik")]
        recs = [{"place_id": "p%d" % i, "name": n, "website": w}
                for i, (n, w) in enumerate(others + portal + shops + chain + practice)]
        db.put_places([(r, filters.store_keys(r)) for r in recs])
        in_memory = website.learn_shared_sites({r["place_id"]: r for r in recs})
        self.assertEqual(website.learn_shared_sites_from_store(), in_memory)
        self.assertEqual(in_memory, {"portal.example": "directory", "shops.example": "builder"})
        website.LEARNED_SHARED.clear()


class Fetch(unittest.TestCase):
    """website._fetch against a fake http_text: which addresses it tries, in which order."""

    def run_fetch(self, url, answers):
        from leadvark import common
        tried = []

        def http_text(u, **k):
            tried.append(u)
            answer = answers.get(u, common.HttpError(0, "no answer"))
            if isinstance(answer, Exception):
                raise answer
            return answer
        old, common.http_text = common.http_text, http_text
        try:
            return website._fetch(url), tried
        finally:
            common.http_text = old

    def test_a_refusal_over_https_is_not_retried_over_plain_http(self):
        # An http retry after a refusal can reach the internet provider's notice page instead of the business.
        from leadvark import common
        result, tried = self.run_fetch("https://copperpot.example/", {
            "https://copperpot.example/": common.HttpError(403, ""),
            "http://copperpot.example/": ("http://isp-notice.example/", 200, "<p>Your bundle</p>")})
        self.assertEqual(result, (None, "HTTP 403"))
        self.assertEqual(tried, ["https://copperpot.example/"])

    def test_no_https_at_all_still_falls_back_to_http(self):
        result, tried = self.run_fetch("https://copperpot.example/", {
            "http://copperpot.example/": ("http://copperpot.example/", 200, "<p>Copper Pot Kitchen</p>")})
        self.assertEqual(result[0], "http://copperpot.example/")
        self.assertEqual(len(tried), 2)

    def test_a_listed_http_address_is_still_tried_after_https_refuses(self):
        from leadvark import common
        result, tried = self.run_fetch("http://copperpot.example/", {
            "https://copperpot.example/": common.HttpError(404, ""),
            "http://copperpot.example/": ("http://copperpot.example/", 200, "<p>Copper Pot Kitchen</p>")})
        self.assertEqual(result[0], "http://copperpot.example/")

    def test_a_provider_page_in_place_of_a_listed_http_site_is_not_trusted(self):
        # https refused (403), and the listed http address ends on the internet provider's notice page.
        from leadvark import common
        notice = ("http://notice.isp.example/redirect.html", 200, "<title>Redirection Page</title>")
        result, tried = self.run_fetch("http://www.dogsaloon.example/", {
            "https://www.dogsaloon.example/": common.HttpError(403, ""), "http://www.dogsaloon.example/": notice})
        self.assertEqual(result, (None, "HTTP 403"))
        result, tried = self.run_fetch("http://www.dogsaloon.example/", {"http://www.dogsaloon.example/": notice})
        self.assertEqual(result, (None, "swapped"))
        out = website.read_site({"website": "http://www.dogsaloon.example/"}, fetch=lambda u: result, check_mx=False)
        self.assertIn("another site's page came back in its place", out["dropped"])
        self.assertEqual(out["website"], "http://www.dogsaloon.example/")

    def test_a_move_to_another_https_site_or_the_same_host_is_still_read(self):
        for final in ("https://www.newname.example/", "http://dogsaloon.example/home"):
            result, tried = self.run_fetch("http://www.dogsaloon.example/", {
                "http://www.dogsaloon.example/": (final, 200, "<p>The Dog Saloon</p>")})
            self.assertEqual(result[0], final)

    def test_an_address_that_does_not_exist_is_said_so_and_tried_once(self):
        # An expired domain is worth naming; "website did not answer" would hide it.
        from leadvark import common
        gone = common.HttpError(0, "URLError: getaddrinfo failed")
        gone.address_not_found = True
        # Windows gives this error also when the PC is offline or its DNS is stuck: the address book is asked too.
        old_gone = website.name_gone
        self.addCleanup(lambda: setattr(website, "name_gone", old_gone))
        for dns_says_gone, want in ((False, ""), (True, "address not found")):
            website.name_gone = lambda host, g=dns_says_gone: g
            result, tried = self.run_fetch("https://gone-gym.example/", {"https://gone-gym.example/": gone})
            self.assertEqual(result, (None, want))
        self.assertEqual(tried, ["https://gone-gym.example/"])
        out = website.read_site({"website": "https://gone-gym.example/"}, fetch=lambda u: result, check_mx=False)
        self.assertEqual(out["dropped"],
                         "the website's address does not exist (the domain may have expired), so it was not read")
        self.assertEqual(out["website"], "https://gone-gym.example/")

    def test_only_what_the_site_itself_said_is_believed_at_once(self):
        # A router, a provider's notice page or an office proxy can answer in the site's place, but not over https.
        from leadvark import common
        private = common.HttpError(0, "private")
        private.private = True
        gone, busy, page = common.HttpError(0, "timed out"), common.HttpError(500, ""), "<p>A page of nobody</p>"
        s, p = "https://bar-lane.example/", "http://bar-lane.example/"
        for listed, answers, again in (
                (s, {s: common.HttpError(403, "")}, False), (s, {s: busy}, False), (s, {s: common.HttpError(503, "")}, True), (s, {s: gone, p: gone}, True),
                (s, {s: private}, True), (s, {s: gone, p: busy}, True), (p, {s: gone, p: busy}, True),
                (s, {s: gone, p: ("http://notice.example/", 200, page)}, True),
                (p, {s: gone, p: ("https://notice.example/", 200, page)}, True),
                (p, {s: gone, p: (p, 200, page)}, True), (s, {s: (s, 200, page)}, False),
                (p, {s: gone, p: (p, 200, "<p>Bar Lane, 0161 496 0101</p>")}, False)):
            result, _tried = self.run_fetch(listed, answers)
            out = website.read_site({"name": "Bar Lane", "website": listed, "phone_intl": "+441614960101"},
                                    fetch=lambda u, r=result: r, check_mx=False)
            self.assertEqual(out["read_again"], again, (listed, answers, out["dropped"]))
            self.assertNotIn("plain HTTP", out["dropped"])
        # robots.txt: "read nothing" is also how somebody else's error page is read.
        self.assertTrue(website.read_site({"name": "Bar Lane", "website": s}, robots=lambda u: False)["read_again"])

    def test_a_contact_page_that_did_not_answer_makes_the_site_doubtful(self):
        home = "<h1>Bar Lane</h1><p>0161 496 0101</p><a href='/contact'>Contact</a>"
        for reason, again in (("", True), ("HTTP 404", False)):
            out = website.read_site({"name": "Bar Lane", "website": "https://bar-lane.example/",
                                     "phone_intl": "+441614960101"}, check_mx=False,
                                    fetch=lambda u, r=reason: (None, r) if "contact" in u else (u, home))
            self.assertEqual((out["pages"], out["read_again"]), (1, again))
        # With an email from the other page, the missing one no longer matters.
        home += "<a href='/about-us'>About us</a>"
        out = website.read_site({"name": "Bar Lane", "website": "https://bar-lane.example/",
                                 "phone_intl": "+441614960101"}, check_mx=False, fetch=lambda u: (None, "")
                                if "contact" in u else (u, "hi@bar-lane.example" if "about" in u else home))
        self.assertEqual((out["email"], out["read_again"]), ("hi@bar-lane.example", False))

    def test_the_web_reader_tells_a_missing_address_from_a_slow_server(self):
        import socket
        import urllib.error
        import urllib.request
        from leadvark import common
        for raised, missing in ((urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), True),
                                (urllib.error.URLError(socket.timeout("timed out")), False),
                                (socket.timeout("timed out"), False)):
            def urlopen(*a, **k):
                raise raised
            old, common._open = common._open, urlopen
            old_resolve, common._resolve = common._resolve, lambda host, port: []
            try:
                with self.assertRaises(common.HttpError) as caught:
                    common.http_text("https://gone-gym.example/")
            finally:
                common._open, common._resolve = old, old_resolve
            self.assertEqual((caught.exception.code, caught.exception.address_not_found), (0, missing))


if __name__ == "__main__":
    unittest.main()


class HostilePages(unittest.TestCase):
    """Pages written to slow Leadvark down or mislead it: each must cost little and say nothing false."""

    def test_unclosed_tags_take_linear_time(self):
        # A pattern like <style\b.*?</style> restarted at every unclosed "<style": minutes for one page.
        import time
        for page in ("<style" * 300000, "<script" * 250000, "<!--" * 375000, "<meta " * 250000):
            start = time.time()
            website.strip_code(page)
            website.has_mobile_layout(page)
            self.assertLess(time.time() - start, 3, page[:8])

    def test_code_blocks_go_and_structured_data_stays(self):
        page = ('<p>Open</p><!-- note --><style>.a{}</style><script>var x=1</script>'
                '<script type="application/ld+json">{"telephone": "+441614960101"}</script><p>daily</p>'
                '<scripted>kept</scripted><script>never closed')
        clean = website.strip_code(page)
        for gone in ("note", ".a{}", "var x", "never closed"):
            self.assertNotIn(gone, clean)
        for kept in ("Open", "daily", "+441614960101", "<scripted>kept"):
            self.assertIn(kept, clean)

    def test_a_booking_page_with_time_slots_is_not_gambling(self):
        page = ("<html><body><h1>Smile Dental</h1><p>Choose a slot. Morning slots and evening slots. Book your slot "
                "online. New patient bonus.</p>" + "<p>Our team cares for your teeth.</p>" * 10 + "</body></html>")
        rec = {"name": "Smile Dental", "phone_intl": "+441614960199", "city": "Leeds",
               "website": "https://smile.example/"}
        out = website.read_site(rec, fetch=fake_fetch({"https://smile.example/": ("https://smile.example/", page)}), check_mx=False)
        self.assertEqual(out["website"], "https://smile.example/")
        self.assertNotIn("gambling", out["dropped"])

    def test_one_gambling_word_repeated_is_not_enough(self):
        page = "<p>" + "Poker night every Friday. " * 5 + "</p>"
        rec = {"name": "The Anchor", "phone_intl": "+441614960198", "city": "Leeds",
               "website": "https://anchor.example/"}
        out = website.read_site(rec, fetch=fake_fetch({"https://anchor.example/": ("https://anchor.example/", page)}), check_mx=False)
        self.assertNotIn("gambling", out["dropped"])

    def test_a_site_that_says_no_to_programs_is_not_read(self):
        rec = dict(BISTRO)
        out = website.read_site(rec, fetch=lambda u: self.fail("fetched despite robots.txt"), check_mx=False,
                                robots=lambda u: False)
        self.assertEqual(out["website"], BISTRO["website"])        # kept: the business still owns it
        self.assertIn("robots.txt", out["dropped"])

    def test_robots_rules(self):
        page = "https://shop.example/contact"
        self.assertTrue(website.robots_allow("", page))                              # no robots.txt
        self.assertFalse(website.robots_allow("User-agent: *\nDisallow: /", page))
        self.assertTrue(website.robots_allow("User-agent: *\nDisallow: /cart", page))
        self.assertFalse(website.robots_allow("User-agent: Leadvark\nDisallow: /", page))
        self.assertTrue(website.robots_allow("User-agent: Googlebot\nDisallow: /", page))

    def test_robots_answers_follow_the_standard(self):
        from leadvark import common
        answers = {"https://a.example/robots.txt": common.HttpError(404, "", ""),
                   "https://b.example/robots.txt": common.HttpError(503, "", ""),
                   "https://c.example/robots.txt": ("https://c.example/robots.txt", 200, "User-agent: *\nDisallow: /")}

        def http_text(url, **k):
            got = answers[url]
            if isinstance(got, Exception):
                raise got
            return got
        old = common.http_text
        common.http_text = http_text
        try:
            cache = {}
            self.assertTrue(website.allowed_by_robots("https://a.example/", cache))     # none: all allowed
            self.assertFalse(website.allowed_by_robots("https://b.example/", cache))    # server error: not now
            self.assertFalse(website.allowed_by_robots("https://c.example/", cache))    # says no
        finally:
            common.http_text = old

    def test_a_slow_site_is_not_asked_for_its_contact_pages(self):
        asked = []
        pages = {"https://harbourlane.example/": ("https://harbourlane.example/", fixture("site_good_home.html")),
                 "https://harbourlane.example/contact-us": ("https://harbourlane.example/contact-us",
                                                            fixture("site_good_contact.html"))}
        old = website.SITE_SECONDS
        website.SITE_SECONDS = -1                     # the home page already used up the site's time
        try:
            out = website.read_site(dict(BISTRO), fetch=lambda u: asked.append(u) or fake_fetch(pages)(u),
                                    check_mx=False)
        finally:
            website.SITE_SECONDS = old
        self.assertEqual(len(asked), 1)
        self.assertEqual(out["pages"], 1)
        self.assertEqual(out["website"], "https://harbourlane.example/")

    def test_a_page_that_drips_in_slowly_counts_as_not_answering(self):
        import time
        from leadvark import common

        class Drip:
            status = 200
            headers = type("H", (), {"get_content_charset": lambda self: None})()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def geturl(self):
                return "https://slow.example/"

            def read(self, n):
                time.sleep(0.02)
                return b"x"                       # a byte at a time, never the end
        old_open, old_limit, old_public = common._open, common.PAGE_SECONDS, common.public_only
        common._open, common.PAGE_SECONDS, common.public_only = (lambda req, timeout: Drip()), 0.1, (lambda u: None)
        try:
            started = time.monotonic()
            with self.assertRaises(common.HttpError) as caught:
                common.http_text("https://slow.example/")
            self.assertLess(time.monotonic() - started, 2)
            self.assertIn("longer than", str(caught.exception))
        finally:
            common._open, common.PAGE_SECONDS, common.public_only = old_open, old_limit, old_public

    def test_a_private_address_is_named_plainly(self):
        out = website.read_site(dict(BISTRO, website="http://192.168.1.1/"), fetch=lambda u: (None, "private"),
                                check_mx=False)
        self.assertIn("private network", out["dropped"])


class StuckSites(unittest.TestCase):
    """No single website may stop or stall a run: malformed links, slow drips and sites that never finish."""

    def test_a_malformed_link_is_skipped(self):
        home = ("<html><body><h1>Harbour Lane Bistro</h1><p>0161 496 0101, Manchester</p>"
                '<a href="https://harbourlane.example]/contact">Contact</a>'
                '<a href="http://[object Object]/kontakt">Kontakt</a></body></html>')
        out = website.read_site(BISTRO, fetch=lambda u: ("https://harbourlane.example/", home), check_mx=False)
        self.assertEqual(out["pages"], 1)
        self.assertEqual(out["website"], "https://harbourlane.example/")

    def serve_pages(self, answers):
        """A local server that answers each connection with the next raw answer in `answers`; returns its address.
        Loopback is private, so public_only is switched off for the test."""
        import socket
        import threading
        from leadvark import common
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)

        def serve():
            for answer in answers:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                conn.recv(65536)
                conn.sendall(answer)
                conn.shutdown(socket.SHUT_WR)
                conn.close()
        threading.Thread(target=serve, daemon=True).start()
        old_public = common.public_only
        common.public_only = lambda url: None
        self.addCleanup(setattr, common, "public_only", old_public)
        self.addCleanup(srv.close)
        return "http://127.0.0.1:%d/" % srv.getsockname()[1]

    def test_an_ordinary_page_from_a_real_server_is_read_whole(self):
        # The everyday case: the server sends the page and closes. Python closes its side as soon as the last byte
        # is in, so the reader must not touch the socket after that (on Windows that raised "not a socket", and
        # every such site came out as "did not answer").
        from leadvark import common
        page = b"<html><body><p>Harbour Lane Bistro</p>" + b"<p>menu</p>" * 9000 + b"</body></html>"
        url = self.serve_pages([
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: %d\r\n\r\n%s"
            % (len(page), page),
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n"
            b"%x\r\n%s\r\n0\r\n\r\n" % (len(page), page),
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 11\r\n\r\n<p>tiny</p>"])
        for want in (len(page), len(page), 11):
            final, status, text = common.http_text(url)
            self.assertEqual((status, len(text)), (200, want))

    def test_a_real_server_dripping_bytes_is_cut_off_at_the_page_limit(self):
        import socket
        import threading
        import time
        from leadvark import common
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        stop = threading.Event()

        def serve():
            conn, _ = srv.accept()
            conn.recv(4096)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 100000\r\n\r\n")
            while not stop.is_set():               # one byte every 0.3 s: each byte resets a plain socket timeout
                try:
                    conn.sendall(b"x")
                except OSError:
                    break
                time.sleep(0.3)
            conn.close()
        threading.Thread(target=serve, daemon=True).start()
        old_limit, old_public = common.PAGE_SECONDS, common.public_only
        common.PAGE_SECONDS, common.public_only = 1.0, (lambda url: None)    # loopback is private on purpose
        try:
            started = time.monotonic()
            with self.assertRaises(common.HttpError):
                common.http_text("http://127.0.0.1:%d/" % srv.getsockname()[1], timeout=20)
            self.assertLess(time.monotonic() - started, 3)
        finally:
            common.PAGE_SECONDS, common.public_only = old_limit, old_public
            stop.set()
            srv.close()

    def test_a_site_that_never_finishes_is_left_behind(self):
        import threading
        import time
        from leadvark import common
        never = threading.Event()

        def fn(x):
            if x == "stuck":
                never.wait(30)
            return x.upper()
        started = time.monotonic()
        out = common.map_with_deadline(fn, ["a", "stuck", "b", "c"], 2, 0.5, lambda x: "late:" + x)
        self.assertEqual(out, ["A", "late:stuck", "B", "C"])
        self.assertLess(time.monotonic() - started, 5)
        never.set()

    def test_a_page_of_empty_indented_blocks_is_read_in_well_under_a_second(self):
        import time
        page = ("<html><body><p>Mail: bookings (at) harbourlane (dot) co (dot) uk</p>"
                + ("<div>\n" + " " * 12 + "</div>\n") * 20000 + " " * 200000 + "</body></html>")
        started = time.monotonic()
        found = website.emails_in(page, "harbourlane.co.uk")
        self.assertLess(time.monotonic() - started, 3)       # was minutes: the spaces made the work grow squared
        self.assertEqual(found, ["bookings@harbourlane.co.uk"])

    def test_an_error_inside_the_reader_is_raised_like_map(self):
        from leadvark import common

        def fn(x):
            if x == 2:
                raise RuntimeError("boom")
            return x
        with self.assertRaises(RuntimeError):
            common.map_with_deadline(fn, [1, 2, 3], 2, 5, lambda x: None)
