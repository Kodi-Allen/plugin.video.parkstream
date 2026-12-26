#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Copyright (C) 2026 Kodi-Allen
# SPDX-License-Identifier: GPL-2.0-only
"""Read the episode list from the official South Park websites.

The website redirects every viewer to the site responsible for their country. The list and the
episode pages are taken from that site, so ParkStream offers what the site offers there.
"""

import json
import re
from urllib.parse import quote, urljoin, urlsplit

from stream_resolver import REGION_DOMAINS


SERIES_ID = "27964d3c-ecfd-11e0-aca6-0026b9414f30"
US_HOST = "southpark.cc.com"
GERMAN_HOST = "www.southpark.de"
# These sites write 17/12/1997, the other ones 12/17/1997 or 17.12.1997
DAY_FIRST_HOSTS = ("www.southparkstudios.com.br", "www.southpark.lat")


class CatalogueError(Exception):
	pass


def site_url(region, landing_url):
	"""The language edition for the region setting on the site the viewer was sent to."""
	parts = urlsplit(landing_url)
	if not parts.scheme or not parts.netloc:
		raise CatalogueError("Unexpected address: {}".format(landing_url))
	base = "{}://{}".format(parts.scheme, parts.netloc)
	if parts.netloc == GERMAN_HOST and region != "de":
		return base + "/en"
	if parts.netloc == US_HOST and region in ("es", "lat"):
		return base + "/es"
	return base


def list_url(site):
	namespace = "southparkstudios.com" if urlsplit(site).netloc == US_HOST else "southpark.intl"
	mgid = "mgid:arc:series:{}:{}".format(namespace, SERIES_ID)
	return "{}/api/context/{}/episode/1/50".format(site, quote(mgid, safe=""))


def iso_date(value, day_first=False):
	match = re.match(r"^(\d{1,2})([./])(\d{1,2})[./](\d{4})$", value or "")
	if not match:
		return ""
	first, separator, second, year = match.groups()
	day, month = (first, second) if separator == "." or day_first else (second, first)
	return "{}-{:02d}-{:02d}".format(year, int(month), int(day))


def seconds(value):
	parts = (value or "").split(":")
	if not all(part.isdigit() for part in parts):
		return 0
	total = 0
	for part in parts:
		total = total * 60 + int(part)
	return total


def parse_episodes(data, site):
	"""Every numbered episode, sorted; "available" tells whether the site plays it here."""
	items = data.get("items") if isinstance(data, dict) else None
	if not isinstance(items, list):
		raise CatalogueError("The episode list is missing")
	day_first = urlsplit(site).netloc in DAY_FIRST_HOSTS
	seasons = {}
	for item in items:
		url = item.get("url") or ""
		number = re.search(r"-(\d+)-ep-(\d+)$", url)
		if not number:
			continue
		media = item.get("media") or {}
		meta = item.get("meta") or {}
		seasons.setdefault(int(number.group(1)), []).append({
			"uuid": item.get("id", ""),
			"season": int(number.group(1)),
			"episode": int(number.group(2)),
			"title": meta.get("subHeader") or "",
			"details": meta.get("description") or "",
			"date": iso_date(meta.get("date"), day_first),
			"image": (media.get("image") or {}).get("url") or "",
			"duration": seconds(media.get("duration")),
			"url": urljoin(site, url),
			"available": not media.get("lockedLabel") and not media.get("authorization"),
		})
	episodes = []
	for season in sorted(seasons):
		entries = seasons[season]
		if len(set(entry["episode"] for entry in entries)) < len(entries):
			# The site numbers some episodes twice (English season 5): count by first airing
			entries.sort(key=lambda entry: (entry["date"], entry["episode"]))
			for position, entry in enumerate(entries, 1):
				entry["episode"] = position
		entries.sort(key=lambda entry: entry["episode"])
		episodes.extend(entries)
	if not episodes:
		raise CatalogueError("The episode list is empty")
	return episodes


def fetch_episodes(region, find_landing_url, http_get):
	"""find_landing_url(url) follows the redirects, http_get(url) returns the text."""
	parts = urlsplit(REGION_DOMAINS[region])
	landing_url = find_landing_url("{}://{}/".format(parts.scheme, parts.netloc))
	site = site_url(region, landing_url)
	return parse_episodes(json.loads(http_get(list_url(site))), site)
