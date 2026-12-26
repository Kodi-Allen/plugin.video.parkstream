# Copyright (C) 2026 Kodi-Allen
# SPDX-License-Identifier: GPL-2.0-only
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import catalogue


def item(url, title="Title", date="13.08.1997", locked=None, uuid="id"):
	return {
		"id": uuid, "url": url,
		"media": {"image": {"url": "https://images.paramount.tech/x?quality=0.7"}, "authorization": None,
			"duration": "21:59", "lockedLabel": locked},
		"meta": {"subHeader": title, "description": "Text", "date": date},
	}


class SiteTest(unittest.TestCase):
	def test_language_editions(self):
		german = "https://www.southpark.de/"
		us = "https://southpark.cc.com/"
		self.assertEqual(catalogue.site_url("de", german), "https://www.southpark.de")
		self.assertEqual(catalogue.site_url("en", german), "https://www.southpark.de/en")
		self.assertEqual(catalogue.site_url("eu", german), "https://www.southpark.de/en")
		self.assertEqual(catalogue.site_url("en", us), "https://southpark.cc.com")
		self.assertEqual(catalogue.site_url("es", us), "https://southpark.cc.com/es")
		self.assertEqual(catalogue.site_url("se", "https://www.southparkstudios.nu/"), "https://www.southparkstudios.nu")
		self.assertRaises(catalogue.CatalogueError, catalogue.site_url, "en", "")

	def test_namespace_depends_on_the_site(self):
		self.assertIn("southparkstudios.com%3A", catalogue.list_url("https://southpark.cc.com/es"))
		self.assertIn("southpark.intl%3A", catalogue.list_url("https://www.southpark.de/en"))


class EpisodeTest(unittest.TestCase):
	def parse(self, items, site="https://www.southpark.de/en"):
		return catalogue.parse_episodes({"items": items}, site)

	def test_fields(self):
		episode = self.parse([item("/en/episodes/abc/south-park-pilot-season-1-ep-9", "Pilot")])[0]
		self.assertEqual((episode["season"], episode["episode"], episode["title"]), (1, 9, "Pilot"))
		self.assertEqual(episode["url"], "https://www.southpark.de/en/episodes/abc/south-park-pilot-season-1-ep-9")
		self.assertEqual((episode["date"], episode["duration"]), ("1997-08-13", 1319))
		self.assertTrue(episode["available"])

	def test_locked_episodes_are_marked(self):
		episodes = self.parse([item("/folgen/a/x-staffel-29-ep-1", locked="Zur Zeit nicht verfügbar")])
		self.assertFalse(episodes[0]["available"])

	def test_entries_without_a_number_are_left_out(self):
		episodes = self.parse([item("/en/episodes/a/concert-ep-1"), item("/episodios/b/x-temporada-2-ep-3")])
		self.assertEqual([(e["season"], e["episode"]) for e in episodes], [(2, 3)])

	def test_numbers_used_twice_are_counted_by_date(self):
		episodes = self.parse([
			item("/e/a/x-season-5-ep-3", "B", "11.07.2001"), item("/e/b/x-season-5-ep-2", "A", "27.06.2001"),
			item("/e/c/x-season-5-ep-3", "0", "20.06.2001"), item("/e/d/x-season-6-ep-7", "Other", "20.06.2002")])
		self.assertEqual([(e["season"], e["episode"], e["title"]) for e in episodes],
			[(5, 1, "0"), (5, 2, "A"), (5, 3, "B"), (6, 7, "Other")])

	def test_dates_per_site(self):
		url = "/episodes/a/x-season-9-ep-1"
		self.assertEqual(self.parse([item(url, date="03/09/2005")], "https://southpark.cc.com")[0]["date"], "2005-03-09")
		self.assertEqual(self.parse([item(url, date="09/03/2005")], "https://www.southpark.lat")[0]["date"], "2005-03-09")
		self.assertEqual(self.parse([item(url, date=None)])[0]["date"], "")

	def test_empty_answers_raise(self):
		for data in ({}, {"items": []}, [], {"items": [item("/video-clips/x")]}):
			self.assertRaises(catalogue.CatalogueError, catalogue.parse_episodes, data, "https://www.southpark.de")

	def test_fetch_follows_the_redirect(self):
		asked = []
		def landing(url):
			asked.append(url)
			return "https://southpark.cc.com/"
		def get(url):
			asked.append(url)
			return json.dumps({"items": [item("/episodes/a/x-season-8-ep-5", date="03/17/2004")]})
		episodes = catalogue.fetch_episodes("en", landing, get)
		self.assertEqual(asked[0], "https://www.southpark.de/")
		self.assertTrue(asked[1].startswith("https://southpark.cc.com/api/context/"))
		self.assertEqual(episodes[0]["url"], "https://southpark.cc.com/episodes/a/x-season-8-ep-5")


if __name__ == "__main__":
	unittest.main()
