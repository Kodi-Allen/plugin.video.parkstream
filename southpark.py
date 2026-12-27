#!/usr/bin/python
# -*- coding: utf-8 -*-
# ParkStream, based on plugin.video.southpark_unofficial
# Copyright (C) 2015-2023 Giovanni Dante Grazioli (wargio) and contributors
# Copyright (C) 2026 Kodi-Allen (modified for ParkStream)
# SPDX-License-Identifier: GPL-2.0-only
import sys, os
import json as _json
import random
import datetime
import xbmc
import xbmcplugin
import xbmcgui
import xbmcaddon
import time
from catalogue import fetch_episodes
from stream_resolver import (StreamResolutionError, adaptive_properties, needs_adaptive,
	reduce_master_playlist, resolve_episode_stream)

# .major cannot be used in older versions, like kodi 16.
IS_PY3 = sys.version_info[0] > 2

if IS_PY3:
	from urllib.request import Request
	from urllib.request import urlopen
	from urllib.parse import unquote_plus
else:
	from urllib2 import Request, urlopen
	from urllib import unquote_plus

KODI_VERSION_MAJOR = int(xbmc.getInfoLabel('System.BuildVersion')[0:2])

if KODI_VERSION_MAJOR > 18:
	import xbmcvfs

USER_AGENT = 'Mozilla/5.0 (Windows NT 6.1; rv:25.0) Gecko/20100101 Firefox/25.0'
WARNING_TIMEOUT_LONG  = 7000
WARNING_TIMEOUT_SHORT = 3000
HTTP_TIMEOUT = 20
CATALOGUE_MAX_AGE = 12 * 3600
ADAPTIVE_ADDON = "inputstream.adaptive"

SHOW_TITLE     = "South Park"
IMAGE_HOST_OLD = "images.viacbs.tech"
IMAGE_HOST     = "images.paramount.tech"
IMAGE_WIDTH    = 1920

SEASON_PLOT_LANGUAGES = {
	"en": "en", "es": "es", "de": "de", "se": "sv",
	"eu": "en", "br": "pt", "lat": "es"
}

PLUGIN_MODE_SEASON      = "sp:season"
PLUGIN_MODE_RANDOM      = "sp:random"
PLUGIN_MODE_SEARCH      = "sp:search"
PLUGIN_MODE_PLAY_EP     = "sp:play"
PLUGIN_MODE_UNAVAILABLE = "sp:unavailable"
PLUGIN_MODE_PREMIERE    = "sp:beforepremiere"
PLUGIN_MODE_CLEARCACHE  = "sp:clearcache"

def log_debug(message):
	xbmc.log("[parkstream] {}".format(message), xbmc.LOGDEBUG)

def log_error(message):
	xbmc.log("[parkstream] {}".format(message), xbmc.LOGERROR)

def _unescape(s):
	htmlCodes = [["'", '&#39;'],['"', '&quot;'],['', '&gt;'],['', '&lt;'],['&', '&amp;']]
	for code in htmlCodes:
		s = s.replace(code[1], code[0])
	return s

def _date(string):
	if string != "":
		try:
			return datetime.datetime.fromtimestamp(int(string)).strftime('%Y-%m-%d %H:%M:%S')
		except:
			pass
		parts = string.split("/")
		if len(parts) == 3:
			try:
				return "{0:04d}-{1:02d}-{2:02d}".format(int(parts[2]), int(parts[0]), int(parts[1]))
			except ValueError:
				pass
	return string

def _season_premiere(episodes):
	dates = []
	for episode in episodes:
		value = _date(episode.get("date", ""))
		for date_format in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y"):
			try:
				parsed = time.strptime(value, date_format)
				dates.append((parsed.tm_year, parsed.tm_mon, parsed.tm_mday))
				break
			except (TypeError, ValueError):
				pass
	return "{:04d}-{:02d}-{:02d}".format(*min(dates)) if dates else ""

def _load_season_plots(path):
	try:
		with open(path, "r", encoding="utf-8") as metadata_file:
			return _json.load(metadata_file).get("plots", {})
	except (IOError, OSError, ValueError) as e:
		log_error("Cannot load season plots: {}".format(e))
		return {}

def _load_episode_metadata(path):
	try:
		with open(path, "r", encoding="utf-8") as metadata_file:
			return _json.load(metadata_file).get("episodes", {})
	except (IOError, OSError, ValueError) as e:
		log_error("Cannot load episode metadata: {}".format(e))
		return {}

def _season_plot(plots, language, season):
	season = str(season)
	plot_language = SEASON_PLOT_LANGUAGES.get(language, "en")
	return plots.get(plot_language, {}).get(season, plots.get("en", {}).get(season, ""))

def _artwork(url):
	if not isinstance(url, str) or not url.startswith("http"):
		return url
	url = url.replace(IMAGE_HOST_OLD, IMAGE_HOST)
	if IMAGE_HOST in url:
		return "{0}?width={1}".format(url.split("?")[0], IMAGE_WIDTH)
	return url

def _encode(string):
	if IS_PY3:
		if isinstance(string, (bytes, bytearray)):
			return string.decode("utf-8")
		return string
	try:
		return string.encode('UTF-8','replace')
	except UnicodeError:
		return string

def _http_get(url, json=False):
	#log_debug("http get: {0}".format(url))
	if len(url) < 1:
		return None
	req = Request(url)
	req.add_header('User-Agent', USER_AGENT)
	response = urlopen(req, timeout=HTTP_TIMEOUT)
	data = response.read()
	response.close()
	if IS_PY3:
		data = data.decode("utf-8")
	if json:
		data = _json.loads(data, strict=False)
	return data

def _landing_url(url):
	req = Request(url)
	req.add_header('User-Agent', USER_AGENT)
	response = urlopen(req, timeout=HTTP_TIMEOUT)
	try:
		return response.geturl()
	finally:
		response.close()

def _bandwidth_limit():
	"""Kodi's own limit for internet connections in bits per second, 0 = none"""
	try:
		answer = xbmc.executeJSONRPC(_json.dumps({"jsonrpc": "2.0", "id": 1,
			"method": "Settings.GetSettingValue", "params": {"setting": "network.bandwidth"}}))
		return int(_json.loads(answer)["result"]["value"]) * 1000
	except (KeyError, TypeError, ValueError):
		return 0

def _adaptive_ready():
	"""True if inputstream.adaptive can be used; Kodi asks the user to add or enable it if not"""
	enabled = "System.AddonIsEnabled({})".format(ADAPTIVE_ADDON)
	if xbmc.getCondVisibility(enabled):
		return True
	action = "EnableAddon" if xbmc.getCondVisibility("System.HasAddon({})".format(ADAPTIVE_ADDON)) else "InstallAddon"
	xbmc.executebuiltin("{}({})".format(action, ADAPTIVE_ADDON), True)
	return xbmc.getCondVisibility(enabled)

def _decode_dictionary(string):
	newd = {}
	if string:
		tokens = string[1:].split("&")
		for pair in tokens:
			split = pair.split('=')
			if (len(split)) == 2:
				newd[split[0]] = split[1]
	return newd

def _translation(addon, id):
	return _encode(addon.getLocalizedString(id))

def _premier_timeout(premiere):
	try:
		diff = int(premiere) - int(time.time())
	except ValueError:
		date = time.strptime(premiere, "%d.%m.%Y") # 30.09.2015
		diff = int(time.mktime(date)) - int(time.time())
		
	if diff < 0:
		diff = 0;
	days = int(diff / 86400)
	hours = int((diff % 86400) / 3600)
	mins =  int((diff % 3600) / 60)
	if KODI_VERSION_MAJOR < 17:
		return "%02dd %02dh %02dm".format(days, hours, mins)
	return "{:02d}d {:02d}h {:02d}m".format(days, hours, mins)

def _read_catalogue(path):
	try:
		with open(path, "r", encoding="utf-8") as fp:
			stored = _json.load(fp)
		if stored["episodes"]:
			return stored
	except (IOError, OSError, ValueError, KeyError, TypeError):
		pass
	return None

def _load_data(lang, path):
	path   = path.format(lang)
	stored = _read_catalogue(path)
	if stored and 0 <= time.time() - stored.get("time", 0) < CATALOGUE_MAX_AGE:
		return SP_Data(stored["episodes"])
	try:
		episodes = fetch_episodes(lang, _landing_url, _http_get)
	except Exception as e:
		log_error("Cannot load the episode list: {}".format(e))
		# An older list is better than none
		return SP_Data(stored["episodes"] if stored else [])
	try:
		with open(path, "w", encoding="utf-8") as output:
			_json.dump({"time": time.time(), "episodes": episodes}, output)
	except (IOError, OSError) as e:
		log_error("Cannot store the episode list: {}".format(e))
	return SP_Data(episodes)

class SP_I18N(object):
	"""South Park plugin I18N"""
	def __init__(self, addon):
		super(SP_I18N, self).__init__()
		self.ERROR_NO_INTERNET_CONNECTION         = _translation(addon, 30004)
		self.MENU_FEATURED_EPISODES               = _translation(addon, 30005)
		self.MENU_RANDOM_EPISODE                  = _translation(addon, 30006)
		self.MENU_SEARCH_EPISODE                  = _translation(addon, 30013)
		self.MENU_SEASON_EPISODE                  = _translation(addon, 30007)
		self.OPTIONS_AUDIO_LANGUAGE               = _translation(addon, 30000)
		self.OPTIONS_ENABLE_CC                    = _translation(addon, 30012)
		self.OPTIONS_GEOLOCATION                  = _translation(addon, 30001)
		self.OPTIONS_PLAY_DIRECTLY_RANDOM_EPISODE = _translation(addon, 30015)
		self.WARNING_BAD_INTERNET_CONNECTION      = _translation(addon, 30010)
		self.WARNING_UNAVAILABLE_EPISODE          = _translation(addon, 30011)
		self.WARNING_GEOBLOCKED                   = _translation(addon, 30002)
		self.WARNING_LOADING                      = _translation(addon, 30009)
		self.WARNING_LOADING_RANDOM_EPISODE       = _translation(addon, 30003)
		self.WARNING_PREMIERE                     = _translation(addon, 30014)


class KodiParams(object):
	"""Kodi parameters"""
	def __init__(self, param_string):
		super(KodiParams, self).__init__()
		params = _decode_dictionary(param_string)
		self.PARAM_MODE    = unquote_plus(params.get('mode'     , ''))
		self.PARAM_SEASON  = unquote_plus(params.get('season'   , ''))
		self.PARAM_EPISODE = unquote_plus(params.get('episode'  , ''))

	def debug(self):
		log_debug("PARAM_MODE:    {0}".format(self.PARAM_MODE   ))
		log_debug("PARAM_SEASON:  {0}".format(self.PARAM_SEASON ))
		log_debug("PARAM_EPISODE: {0}".format(self.PARAM_EPISODE))

class SP_Paths(object):
	"""South Park plugin Paths"""
	def __init__(self, addon_id):
		super(SP_Paths, self).__init__()
		self.PLUGIN_ICON      = self.translate_path('special://home/addons/{0}/icon.png'.format(addon_id))
		self.DEFAULT_FANART   = self.translate_path('special://home/addons/{0}/fanart.jpg'.format(addon_id))
		self.DEFAULT_IMGDIR   = self.translate_path('special://home/addons/{0}/imgs/'.format(addon_id))
		self.RANDOM_POSTER    = self.translate_path('special://home/addons/{0}/resources/media/random-episode-poster.png'.format(addon_id))
		self.SEASON_PLOTS     = self.translate_path('special://home/addons/{0}/resources/data/season-plots.json'.format(addon_id))
		self.EPISODE_METADATA = self.translate_path('special://home/addons/{0}/resources/data/episode-metadata.json'.format(addon_id))
		self.CLEARLOGO        = self.translate_path('special://home/addons/{0}/resources/media/clearlogo.png'.format(addon_id))
		self.CLEARART         = self.translate_path('special://home/addons/{0}/resources/media/clearart.png'.format(addon_id))
		self.BANNER           = self.translate_path('special://home/addons/{0}/resources/media/banner.jpg'.format(addon_id))
		self.TEMPORARY_FOLDER = self.translate_path('special://temp/{0}'.format(addon_id))
		self.PLUGIN_DATA      = os.path.join(self.TEMPORARY_FOLDER, 'catalogue_{}.json')
		if not os.path.isdir(self.TEMPORARY_FOLDER):
			os.mkdir(self.TEMPORARY_FOLDER, 0o755)

	def clear_cache(self):
		if KODI_VERSION_MAJOR > 18:
			dirs, files = xbmcvfs.listdir(self.TEMPORARY_FOLDER)
			for file in files:
				xbmcvfs.delete(self.TEMPORARY_FOLDER + "/" + file)
		else:
			for file in os.listdir(self.TEMPORARY_FOLDER):
				fpath = self.TEMPORARY_FOLDER + "/" + file
				if os.path.isfile(fpath):
					os.remove(fpath)

	def translate_path(self, path):
		if KODI_VERSION_MAJOR > 18:
			return xbmcvfs.translatePath(path)
		return xbmc.translatePath(path)

class SP_Options(object):
	"""South Park plugin Options"""
	def __init__(self, addon):
		super(SP_Options, self).__init__()
		self.addon = addon
		self.geolocation = ["en", "es", "de", "se", "eu", "br", "lat"]

	def debug(self):
		log_error("OPTIONS Geolocation          {0}".format(self.audio(True)))
		log_error("OPTIONS Show Subtitles       {0}".format(self.show_subtitles()))
		log_error("OPTIONS Play Random Directly {0}".format(self.playrandom()))

	def show_subtitles(self):
		return self.addon.getSetting('cc') == "true"

	def audio(self, as_string=False):
		au = int(self.addon.getSetting('audio_lang'))
		if as_string:
			return self.geolocation[au] 
		return au

	def playrandom(self):
		return self.addon.getSetting('playrandom') == "true"

	def notify_loading(self):
		return self.addon.getSetting('notify_loading') != "false"

class SP_Data(object):
	"""The episodes that can be played at the viewer's location"""
	def __init__(self, episodes):
		super(SP_Data, self).__init__()
		self.known = len(episodes) > 0
		self.seasons = {}
		for episode in episodes:
			if episode["available"]:
				self.seasons.setdefault(episode["season"], []).append(episode)

	def random(self):
		return random.choice([episode for episodes in self.seasons.values() for episode in episodes])

	def episode(self, season, number):
		for episode in self.seasons.get(season, []):
			if episode["episode"] == number:
				return episode
		return None

class SouthParkAddon(object):
	"""South Park Addon"""
	def __init__(self, argv, addon_id='plugin.video.parkstream'):
		super(SouthParkAddon, self).__init__()
		self.addon_id  = addon_id
		self.addon_obj = xbmcaddon.Addon(id=self.addon_id)
		self.argv      = argv
		self.phandle   = int(argv[1])
		self.paths     = SP_Paths    (self.addon_id )
		self.options   = SP_Options  (self.addon_obj)
		self.i18n      = SP_I18N   (self.addon_obj)
		self.data      = _load_data(self.options.audio(True), self.paths.PLUGIN_DATA)
		self.season_plots = _load_season_plots(self.paths.SEASON_PLOTS)
		self.episode_metadata = _load_episode_metadata(self.paths.EPISODE_METADATA)

	def notify(self, text, utime=WARNING_TIMEOUT_SHORT):
		utext      = _encode(text)
		uicon      = _encode(self.paths.PLUGIN_ICON);
		uaddonname = _encode(self.addon_obj.getAddonInfo('name'))
		xbmcgui.Dialog().notification(uaddonname, utext, uicon, utime)

	def notify_no_episodes(self):
		text = self.i18n.WARNING_UNAVAILABLE_EPISODE if self.data.known else self.i18n.ERROR_NO_INTERNET_CONNECTION
		self.notify(text, WARNING_TIMEOUT_LONG)

	def add_directory(self, name, season, mode, iconimage="DefaultFolder.png", plot="", premiered=""):
		u = self.argv[0]+"?mode={0}&season={1}".format(mode, season)
		ok = True
		liz = xbmcgui.ListItem(name)
		if KODI_VERSION_MAJOR > 17:
			liz.setIsFolder(True)
		liz.setArt({'icon': iconimage, 'thumb': iconimage, 'poster': iconimage, 'fanart': self.paths.DEFAULT_FANART,
			'clearlogo': self.paths.CLEARLOGO, 'tvshow.clearlogo': self.paths.CLEARLOGO,
			'clearart': self.paths.CLEARART, 'tvshow.clearart': self.paths.CLEARART,
			'banner': self.paths.BANNER, 'tvshow.banner': self.paths.BANNER})
		info_labels = {"Title": name, "TVShowTitle": SHOW_TITLE, "Season": season, "mediatype": "season"}
		if plot:
			info_labels["Plot"] = plot
		liz.setInfo(type="Video", infoLabels=info_labels)
		info_tag = liz.getVideoInfoTag()
		if premiered:
			info_tag.setPremiered(premiered)
			info_tag.setYear(int(premiered[:4]))
		liz.setProperty("fanart_image", self.paths.DEFAULT_FANART)
		ok = xbmcplugin.addDirectoryItem(handle=self.phandle, url=u, listitem=liz, isFolder=True)
		return ok

	def add_entry(self, name, url, mode, iconimage, desc="", season="", episode="", date="", is_playable=False, poster=None, metadata=None):
		name    = _encode(name)
		desc    = _encode(desc)
		iconimage = _artwork(iconimage)
		url       = "{0}?mode={1}&season={2}&episode={3}".format(self.argv[0], mode, season, episode)
		convdate  = _date(date)
		is_folder = not is_playable
		entry = xbmcgui.ListItem(name)
		if KODI_VERSION_MAJOR > 17:
			entry.setIsFolder(is_folder)
		art = {'thumb': iconimage, 'fanart': self.paths.DEFAULT_FANART,
			'clearlogo': self.paths.CLEARLOGO, 'tvshow.clearlogo': self.paths.CLEARLOGO,
			'clearart': self.paths.CLEARART, 'tvshow.clearart': self.paths.CLEARART,
			'banner': self.paths.BANNER, 'tvshow.banner': self.paths.BANNER}
		if poster:
			art['poster'] = _artwork(poster)
		if IMAGE_HOST in iconimage:
			art['landscape'] = iconimage
		entry.setArt(art)
		entry.setInfo(type="Video", infoLabels={"Title": name, "Plot": desc, "Season": season, "Episode": episode, "Aired": convdate, "Premiered": convdate, "mediatype": "episode"})
		if metadata:
			info_tag = entry.getVideoInfoTag()
			duration = metadata.get("duration")
			genres = metadata.get("genres")
			studio = metadata.get("studio")
			if isinstance(duration, int) and duration > 0:
				info_tag.setDuration(duration)
			if isinstance(genres, list) and genres:
				info_tag.setGenres(genres)
			if isinstance(studio, str) and studio:
				info_tag.setStudios([studio])
		entry.setProperty("fanart_image", self.paths.DEFAULT_FANART)
		entry.setProperty("isPlayable", "true" if is_playable else "false")
		xbmcplugin.setContent(self.phandle, 'episodes')
		return xbmcplugin.addDirectoryItem(handle=self.phandle, url=url, listitem=entry, isFolder=is_folder)

	def create_episodes(self, season):
		#log_debug("SEASON: {}".format(season))
		xbmcplugin.addSortMethod(self.phandle, xbmcplugin.SORT_METHOD_EPISODE)
		for episode in self.data.seasons.get(int(season), []):
			self.add_episode(episode)
		xbmcplugin.endOfDirectory(self.phandle, cacheToDisc=False)

	def add_episode(self, episode):
		ep_mode    = PLUGIN_MODE_PLAY_EP

		ep_title   = _encode(episode['title'])
		ep_image   = _encode(episode['image'])
		ep_desc    = _encode(episode['details'])
		ep_seas    = episode["season"]
		ep_numb    = episode["episode"]
		ep_aird    = episode['date']
		ep_uuid    = episode['uuid']

		metadata = self.episode_metadata.get(ep_uuid) or {"duration": episode["duration"]}
		self.add_entry(ep_title, ep_uuid, ep_mode, ep_image, ep_desc, ep_seas, ep_numb, ep_aird, is_playable=True, metadata=metadata)

	def create_menu(self):
		if not self.data.seasons:
			self.notify_no_episodes()
			xbmcplugin.endOfDirectory(self.phandle, succeeded=False)
			return
		self.add_entry    (self.i18n.MENU_RANDOM_EPISODE   , '', PLUGIN_MODE_RANDOM  , self.paths.RANDOM_POSTER, is_playable=self.options.playrandom(), poster=self.paths.RANDOM_POSTER)
		xbmcplugin.setContent(self.phandle, 'seasons')
		#self.add_entry    (self.i18n.MENU_SEARCH_EPISODE   , '', PLUGIN_MODE_SEARCH  , self.paths.PLUGIN_ICON)
		for i in sorted(self.data.seasons):
			dirname  = "{0} {1}".format(self.i18n.MENU_SEASON_EPISODE, i)
			iconpath = "{0}{1}.jpg".format(self.paths.DEFAULT_IMGDIR, i)
			if not os.path.isfile(iconpath):
				iconpath = _artwork(self.data.seasons[i][0]["image"])
			plot = _season_plot(self.season_plots, self.options.audio(True), i)
			premiered = _season_premiere(self.data.seasons[i])
			self.add_directory(dirname, str(i), PLUGIN_MODE_SEASON, iconpath, plot, premiered)
		xbmcplugin.endOfDirectory(self.phandle, cacheToDisc=False)

	def create_random(self):
		if not self.options.playrandom() and self.options.notify_loading():
			self.notify(self.i18n.WARNING_LOADING_RANDOM_EPISODE, WARNING_TIMEOUT_SHORT)
		if not self.data.seasons:
			self.notify_no_episodes()
		else:
			episode = self.data.random()
			if self.options.playrandom():
				self.play_episode(episode["season"], episode["episode"])
				return
			self.add_episode(episode)
		xbmcplugin.endOfDirectory(self.phandle, cacheToDisc=False)

	def fast_playlist(self, source):
		"""A local playlist with the best quality only; the original address if that fails."""
		try:
			req = Request(source)
			req.add_header('User-Agent', USER_AGENT)
			response = urlopen(req, timeout=HTTP_TIMEOUT)
			try:
				playlist = reduce_master_playlist(
					response.read().decode("utf-8"), response.geturl(), _bandwidth_limit())
			finally:
				response.close()
			if playlist:
				# Not .m3u8: Kodi would take a local file of that name for a list of files
				path = os.path.join(self.paths.TEMPORARY_FOLDER, "episode.hls")
				with open(path, "w", encoding="utf-8") as output:
					output.write(playlist)
				return path
		except Exception as e:
			log_error("Cannot shorten the playlist: {}".format(e))
		return source

	def play_episode(self, season, episode):
		data = self.data.episode(int(season), int(episode))
		if data is None:
			self.notify(self.i18n.WARNING_UNAVAILABLE_EPISODE, WARNING_TIMEOUT_LONG)
			xbmcplugin.endOfDirectory(self.phandle)
			return
		if self.options.notify_loading():
			self.notify("{0} {1}".format(self.i18n.WARNING_LOADING, _encode(data["title"])), WARNING_TIMEOUT_SHORT)
		streams   = []
		subtitles = []
		adaptive  = needs_adaptive(KODI_VERSION_MAJOR)
		try:
			stream = resolve_episode_stream(
				self.options.audio(True), data.get("url"), lambda url: _http_get(url, False))
			if stream["manifest_type"] == "hls":
				if adaptive and not _adaptive_ready():
					log_error("{} is missing, Kodi {} cannot play the episode".format(ADAPTIVE_ADDON, KODI_VERSION_MAJOR))
				streams.append(stream["source"] if adaptive else self.fast_playlist(stream["source"]))
				subtitles.append(None)
			else:
				log_error("Unsupported manifest type: {}".format(stream["manifest_type"]))
		except StreamResolutionError as e:
			log_error("Dynamic stream resolution failed: {}".format(e))

		if len(streams) < 1:
			self.notify(self.i18n.WARNING_UNAVAILABLE_EPISODE, WARNING_TIMEOUT_LONG)
			xbmcplugin.endOfDirectory(self.phandle)
			return

		playlist = None
		parts = len(streams)
		if parts > 1:
			playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
			playlist.clear()

		firstitem = None
		show_subs = self.options.show_subtitles()
		for i in range(0, parts):
			playitem = xbmcgui.ListItem(path=streams[i])
			title = data["title"]
			if len(streams) > 1:
				title = "{title} ({i}/{n})".format(title=title, i=(i + 1), n=parts)

			epimage = _artwork(data["image"])
			playitem.setArt({'icon': epimage, 'thumb': epimage, 'landscape': epimage, 'fanart': self.paths.DEFAULT_FANART,
				'clearlogo': self.paths.CLEARLOGO, 'tvshow.clearlogo': self.paths.CLEARLOGO,
				'clearart': self.paths.CLEARART, 'tvshow.clearart': self.paths.CLEARART,
				'banner': self.paths.BANNER, 'tvshow.banner': self.paths.BANNER})
			playitem.setInfo('video', {'Title': title, 'Plot': data["details"], 'Season': season, 'Episode': episode, 'Aired': _date(data.get("date", "")), 'TVShowTitle': SHOW_TITLE, 'mediatype': 'episode'})
			playitem.setMimeType("application/vnd.apple.mpegurl")
			if adaptive:
				playitem.setContentLookup(False)
				for name, value in adaptive_properties(_bandwidth_limit()).items():
					playitem.setProperty(name, value)

			if subtitles[i] != None and show_subs:
				playitem.setSubtitles([subtitles[i]])

			if i == 0:
				firstitem = playitem
			if playlist != None:
				playlist.add(url=streams[i], listitem=playitem, index=i)

		player = xbmc.Player()
		player.showSubtitles(show_subs)
		if self.phandle == -1:
			## this could be removed..
			if playlist != None:
				player.play(playlist)
			else:
				player.play(listitem=firstitem)
		else:
			xbmcplugin.setResolvedUrl(handle=self.phandle, succeeded=True, listitem=firstitem)
		xbmcplugin.endOfDirectory(self.phandle)


	def handle(self):
		kodi = KodiParams(self.argv[2])
		##kodi.debug()
		##self.options.debug()
		if   kodi.PARAM_MODE == PLUGIN_MODE_SEASON:
			self.create_episodes(kodi.PARAM_SEASON)
			return
		elif kodi.PARAM_MODE == PLUGIN_MODE_PLAY_EP:
			self.play_episode(kodi.PARAM_SEASON, kodi.PARAM_EPISODE)
			return
		elif kodi.PARAM_MODE == PLUGIN_MODE_RANDOM:
			self.create_random()
			return
		#elif kodi.PARAM_MODE == PLUGIN_MODE_SEARCH:
		#	self.create_search()
		elif kodi.PARAM_MODE == PLUGIN_MODE_UNAVAILABLE:
			self.notify(self.i18n.WARNING_UNAVAILABLE_EPISODE, WARNING_TIMEOUT_LONG)
		elif kodi.PARAM_MODE == PLUGIN_MODE_PREMIERE:
			self.notify(self.i18n.WARNING_PREMIERE, WARNING_TIMEOUT_LONG)
		elif kodi.PARAM_MODE == PLUGIN_MODE_CLEARCACHE:
			self.paths.clear_cache()
		elif kodi.PARAM_MODE == '':
			self.create_menu()
		else:
			self.notify("---ERROR---")
			return
