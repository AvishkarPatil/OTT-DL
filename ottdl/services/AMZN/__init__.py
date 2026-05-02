"""
Amazon Prime Video / Amazon VOD service.
Adapted from Unshackle (unshacklee) + Vinetrimmer for OTT-DL bot.

Authorization: Cookies (Amazon/default.txt)
Supported: Widevine + PlayReady (browser-based, SD/HD quality)
"""

import base64
import hashlib
import json
import logging
import os
import random
import re
import secrets
import string
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import yaml

from ottdl.objects.titles import Title, Titles
from ottdl.objects.tracks import AudioTrack, Tracks, Track
from ottdl.services.base import BaseService

log = logging.getLogger("AMZN")


class AMZN(BaseService):
    """Amazon Prime Video / Amazon VOD service."""

    service_tag = "AMZN"
    ALIASES = ["AMZN", "amazon", "prime"]  # required for service auto-discovery
    COOKIE_NAME = "Amazon"  # cookies/Amazon/default.txt

    TITLE_RE = [
        r"^(?:https?://(?:www\.)?(?P<domain>amazon\.(?P<region>com|co\.uk|de|co\.jp)|primevideo\.com)(?:/.+)?/)?(?P<id>[A-Z0-9]{10,}|amzn1\.dv\.gti\.[a-f0-9-]+)",
        r"^(?:https?://(?:www\.)?(?P<domain>amazon\.(?P<region>com|co\.uk|de|co\.jp)|primevideo\.com)(?:/[^?]*)?(?:\?gti=)?)(?P<id>[A-Z0-9]{10,}|amzn1\.dv\.gti\.[a-f0-9-]+)",
    ]

    VIDEO_RANGE_MAP = {
        "SDR": "None",
        "HDR10": "Hdr10",
        "DV": "DolbyVision",
    }

    def __init__(self, service_tag: str, title_id: str, **kwargs):
        # BaseService handles: session, cookies, config, drm_system
        super().__init__(service_tag, title_id, **kwargs)

        self.log = log

        # Playback options
        self.bitrate = kwargs.get("bitrate", "CBR")
        self.player = kwargs.get("player", "html5")
        self.cdn = kwargs.get("cdn", None)
        self.vquality = kwargs.get("vquality", "HD")
        self.amanifest = kwargs.get("amanifest", "CVBR")
        self.aquality = kwargs.get("aquality", "HD")
        self.vcodec = kwargs.get("vcodec", "H264")
        self.range_ = kwargs.get("range_", "SDR")
        self.atmos = kwargs.get("atmos", False)
        self.playready = (getattr(self, "drm_system", "playready") or "playready").lower() == "playready"

        # State
        self.pv = len(title_id) > 10
        self.event = False

        self.region: dict = {}
        self.endpoints: dict = {}
        self.device: dict = {}
        self.device_id: Optional[str] = None
        self.device_token: Optional[str] = None
        self.playbackEnvelope: Optional[str] = None

        # Configure region, endpoints, device
        self._configure()

    # ── Configuration ───────────────────────────────────────────────────────

    def _configure(self):
        """Set up region, endpoints, and device info."""
        self.log.info("Getting Account Region")
        self.region = self._get_region()
        if not self.region:
            raise RuntimeError("Failed to get Amazon account region")

        self.log.info(f" + Region: {self.region.get('code', 'unknown').upper()}")
        self.endpoints = self._prepare_endpoints(self.config["endpoints"], self.region)

        self.session.headers.update({
            "Origin": f"https://{self.region['base']}",
        })

        # Browser device (no device registration needed for SD/HD)
        ua = self.session.headers.get("User-Agent", "")
        self.device_id = hashlib.sha224(("CustomerID" + ua).encode()).hexdigest()
        self.device = {"device_type": self.config["device_types"]["browser"]}

    def _get_region(self) -> dict:
        domain_region = self._get_domain_region()
        if not domain_region:
            domain_region = "us"

        region = self.config["regions"].get(domain_region)
        if not region:
            self.log.warning(f"No region config for: {domain_region}. Defaulting to 'us'.")
            domain_region = "us"
            region = self.config["regions"]["us"]

        region = dict(region)
        region["code"] = domain_region

        if self.pv:
            try:
                res = self.session.get("https://www.primevideo.com", timeout=10).text
                match = re.search(r"ue_furl *= *(['\"])fls-(na|eu|fe)\.amazon\.[a-z.]+\1", res)
                if match:
                    pv_region = match.group(2).lower()
                    pv_manifest = {"na": "atv-ps"}.get(pv_region, f"atv-ps-{pv_region}")
                    region["base_manifest"] = f"{pv_manifest}.primevideo.com"
                    region["base"] = "www.primevideo.com"
            except Exception as e:
                self.log.warning(f"Could not determine PrimeVideo region: {e}")

        return region

    def _get_domain_region(self) -> Optional[str]:
        """Detect region from cookie domain."""
        try:
            from tldextract import extract as tld_extract
            for cookie in self.session.cookies:
                if not cookie.domain_specified:
                    continue
                parsed = tld_extract(cookie.domain)
                if parsed.domain.lower() in ("amazon", "primevideo"):
                    suffix = parsed.suffix.split(".")[-1]
                    return {"com": "us", "uk": "gb"}.get(suffix, suffix)
        except ImportError:
            pass

        for cookie in self.session.cookies:
            domain = cookie.domain or ""
            if "primevideo.com" in domain:
                return "in"
            if "amazon.in" in domain:
                return "in"
        return "us"

    def _prepare_endpoints(self, endpoints: dict, region: dict) -> dict:
        result = {}
        base_manifest = region.get("base_manifest", "atv-ps.amazon.com")
        base = region.get("base", "www.amazon.com")
        us_api = self.config["regions"]["us"]["base_api"]

        for name, uri in endpoints.items():
            if name in ("browse", "playback", "licence", "licence_pr",
                        "session_start", "session_update", "session_end", "xray"):
                result[name] = f"https://{base_manifest}{uri}"
            elif name in ("ontv", "devicelink", "details", "getDetailWidgets", "metadata"):
                host = "www.primevideo.com" if self.pv else base
                result[name] = f"https://{host}{uri}"
            elif name in ("codepair", "register", "token"):
                result[name] = f"https://{us_api}{uri}"
            else:
                result[name] = uri
        return result

    # ── Titles ──────────────────────────────────────────────────────────────

    def get_titles(self) -> Titles:
        res = self.session.get(
            url=self.endpoints["details"],
            params={
                "titleID": self.title_id,
                "isElcano": "1",
                "sections": ["Atf", "Btf"],
            },
            headers={"Accept": "application/json"},
        )

        if not res.ok:
            raise RuntimeError(f"Unable to get title ({res.status_code}): {res.text[:200]}")

        data = res.json().get("widgets", {})
        product_details = data.get("productDetails", {}).get("detail")

        if not product_details:
            degr = res.json().get("degradations", [{}])
            msg = degr[0].get("message", "Unknown error") if degr else "Unknown error"
            raise RuntimeError(f"Unable to get title: {msg}")

        ctx = data.get("pageContext", {})
        if ctx.get("subPageType") == "Event":
            self.event = True

        if ctx.get("subPageType") in ("Movie", "Event"):
            card = data["productDetails"]["detail"]
            title = Title(
                id_=card["catalogId"],
                type_=Title.Types.MOVIE,
                name=product_details["title"],
                year=card.get("releaseYear"),
                source=self.service_tag,
            )
            return Titles([title])
        else:
            titles = []
            seasons = [x.get("titleID") for x in data.get("seasonSelector", [])]
            for season_id in seasons:
                try:
                    sres = self.session.get(
                        url=self.endpoints["details"],
                        params={"titleID": season_id, "isElcano": "1", "sections": "Btf"},
                        headers={"Accept": "application/json"},
                    ).json().get("widgets", {})

                    eps = sres.get("episodeList", {}).get("episodes", [])
                    season_detail = sres.get("productDetails", {}).get("detail", {})
                    season_num = season_detail.get("seasonNumber", 1)
                    series_title = product_details["title"]

                    for ep in eps:
                        ep_detail = ep.get("detail", {})
                        ep_self = ep.get("self", {})
                        t = Title(
                            id_=ep_detail.get("catalogId", ""),
                            type_=Title.Types.TV,
                            name=series_title,
                            year=product_details.get("releaseYear"),
                            season=season_num,
                            episode=ep_self.get("sequenceNumber"),
                            episode_name=ep_detail.get("title"),
                            source=self.service_tag,
                        )
                        titles.append(t)

                    # Pagination
                    pagination = sres.get("episodeList", {}).get("actions", {}).get("pagination", [])
                    token = next(
                        (quote(item.get("token", "")) for item in pagination
                         if item.get("tokenType") == "NextPage"),
                        None,
                    )
                    while token:
                        page = self.session.get(
                            url=self.endpoints["getDetailWidgets"],
                            params={
                                "titleID": self.title_id,
                                "isTvodOnRow": "1",
                                "widgets": json.dumps([{
                                    "widgetType": "EpisodeList",
                                    "widgetToken": token
                                }]),
                            },
                            headers={"Accept": "application/json"},
                        ).json()
                        for item in page.get("widgets", {}).get("episodeList", {}).get("episodes", []):
                            t = Title(
                                id_=item["detail"]["catalogId"],
                                type_=Title.Types.TV,
                                name=series_title,
                                year=product_details.get("releaseYear"),
                                season=season_num,
                                episode=item.get("self", {}).get("sequenceNumber"),
                                episode_name=item["detail"].get("title"),
                                source=self.service_tag,
                            )
                            titles.append(t)
                        pagination = (page.get("widgets", {})
                                      .get("episodeList", {})
                                      .get("actions", {})
                                      .get("pagination", []))
                        token = next(
                            (quote(item.get("token", "")) for item in pagination
                             if item.get("tokenType") == "NextPage"),
                            None,
                        )
                except Exception as e:
                    self.log.warning(f"Error getting season {season_id}: {e}")
                    continue

            return Titles(titles)

    # ── Tracks ──────────────────────────────────────────────────────────────

    def get_tracks(self, title: Title) -> Tracks:
        """Retrieve audio tracks using VT/unshackle 3-manifest strategy.

        Step 1: CBR H264 manifest (always, for baseline audio)
        Step 2: Main manifest (vcodec/bitrate/quality from options)
        Step 3: CVBR H264 HD audio manifest (for higher-bitrate EAC3 tracks)
        """
        tracks = Tracks()

        # ── Step 1: CBR H264 baseline ──────────────────────────────────────
        self.log.info(" + Downloading CBR MPD")
        cbr_manifest = self.get_manifest(
            title,
            video_codec="H264",
            bitrate_mode="CBR",
            quality=self.vquality,
            hdr=None,
            ignore_errors=True,
        )
        if cbr_manifest:
            cbr_chosen = self.choose_manifest(cbr_manifest, self.cdn)
            if cbr_chosen:
                cbr_url = self.clean_mpd_url(cbr_chosen.get("url", ""), optimise=False)
                self.log.debug(f"[D] AMZN: {cbr_url}")
                cbr_proto = self._get_protocol(cbr_manifest)
                cbr_sht = (cbr_manifest.get("sessionization") or {}).get("sessionHandoffToken")
                cbr_tracks = self._parse_mpd(cbr_url, cbr_sht)
                tracks.add(cbr_tracks.audio, warn_only=True)
                self.log.info(f" + CBR manifest: {len(tracks.audio)} audio tracks")

        # ── Step 2: Main manifest ──────────────────────────────────────────
        manifest = self.get_manifest(
            title,
            video_codec=self.vcodec,
            bitrate_mode=self.bitrate,
            quality=self.vquality,
            hdr=self.range_,
            ignore_errors=False,
        )

        chosen = self.choose_manifest(manifest, self.cdn)
        if not chosen:
            raise RuntimeError("No manifests available")

        manifest_url = self.clean_mpd_url(chosen.get("url", ""), optimise=False)
        main_proto = self._get_protocol(manifest)
        main_sht = (manifest.get("sessionization") or {}).get("sessionHandoffToken")

        self.log.debug(f"[D] AMZN: {manifest_url}")
        self.log.info(" + Downloading Manifest")

        main_tracks = self._parse_mpd(manifest_url, main_sht)
        tracks.add(main_tracks.audio, warn_only=True)
        self.log.info(f" + Main manifest: {len(tracks.audio)} audio tracks")

        # Audio metadata fixup (VT-style: use audioTrackId for language)
        for audio in tracks.audio:
            extra = audio.extra if isinstance(audio.extra, dict) else {}
            audio_track_id = extra.get("audioTrackId", "")
            if audio_track_id:
                try:
                    from langcodes import Language
                    audio.language = Language.get(audio_track_id.split("_")[0])
                except Exception:
                    pass
            if extra.get("audioTrackSubtype") == "descriptive":
                audio.descriptive = True

        # ── Step 3: CVBR audio manifest (higher-bitrate EAC3) ──────────────
        need_separate_audio = (
            (self.amanifest == "CVBR" and (self.vcodec, self.bitrate) != ("H264", "CVBR"))
            or (self.amanifest == "CBR" and (self.vcodec, self.bitrate) != ("H264", "CBR"))
            or (self.amanifest == "H265" and self.vcodec != "H265")
            or (self.amanifest != "H265" and self.vcodec == "H265")
        )

        if not need_separate_audio:
            # Force if any language has no >=640kbps track
            by_lang: dict[str, list] = defaultdict(list)
            for a in tracks.audio:
                by_lang[str(a.language)].append(a)
            for lang_list in by_lang.values():
                if not any((x.bitrate or 0) >= 640000 for x in lang_list):
                    need_separate_audio = True
                    break

        if need_separate_audio and not self.atmos:
            manifest_type = self.amanifest or "CVBR"
            self.log.info(
                f"Getting audio from {manifest_type} manifest for potential higher bitrate or better codec"
            )
            audio_manifest = self.get_manifest(
                title=title,
                video_codec="H264",
                bitrate_mode="CVBR",
                quality="HD",
                hdr=None,
                ignore_errors=True,
            )
            if not audio_manifest:
                self.log.warning(f" - Unable to get {manifest_type} audio manifest, skipping")
            else:
                chosen_audio = self.choose_manifest(audio_manifest, self.cdn)
                if not chosen_audio:
                    self.log.warning(f" - No {manifest_type} audio manifests available, skipping")
                else:
                    audio_url = self.clean_mpd_url(chosen_audio.get("url", ""), optimise=False)
                    audio_proto = self._get_protocol(audio_manifest)
                    audio_sht = (audio_manifest.get("sessionization") or {}).get("sessionHandoffToken")

                    self.log.debug(f"[D] AMZN: {audio_url}")
                    self.log.info(" + Downloading Audio Manifest")

                    extra_tracks = self._parse_mpd(audio_url, audio_sht)
                    tracks.add(extra_tracks.audio, warn_only=True)
                    self.log.info(f" + After audio manifest: {len(tracks.audio)} audio tracks")

        # ── Deduplicate by (lang, codec, bitrate, channels) ────────────────
        unique: dict = {}
        for audio in tracks.audio:
            key = (
                str(audio.language),
                audio.codec or "",
                audio.bitrate or 0,
                audio.channels or 0,
                audio.descriptive,
            )
            if key not in unique:
                unique[key] = audio

        result = Tracks(unique.values())
        self.log.info(f" + Final unique audio tracks: {len(result.audio)}")
        return result

    def _get_protocol(self, manifest: dict) -> str:
        return (
            manifest.get("vodPlaybackUrls", {})
            .get("result", {})
            .get("playbackUrls", {})
            .get("urlMetadata", {})
            .get("streamingProtocol", "DASH")
        )

    def _parse_mpd(self, url: str, session_handoff_token: Optional[str] = None) -> Tracks:
        """Parse a DASH MPD and return AudioTrack objects."""
        mpd_text = ""
        for attempt in range(3):
            try:
                import time
                if attempt > 0:
                    time.sleep(1 + attempt)
                resp = self.session.get(url, timeout=30)
                resp.raise_for_status()
                mpd_text = resp.text
                break
            except Exception as e:
                self.log.debug(f"Attempt {attempt + 1} MPD download failed: {e}")
                
                # Fallback: Amazon CDN occasionally throws 500s when custom=true is used
                if attempt == 1 and "custom=true" in url:
                    self.log.info("Removing 'custom=true' query parameter and retrying MPD...")
                    url = url.replace("custom=true&", "").replace("?custom=true", "")
                
                if attempt == 2:
                    self.log.warning(f"Failed to download MPD after 3 tries: {e}")
                    return Tracks()

        ns = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}

        try:
            root = ET.fromstring(mpd_text)
        except ET.ParseError as e:
            self.log.warning(f"MPD parse error: {e}")
            return Tracks()

        audio_tracks = []

        base_tag = root.find("mpd:BaseURL", ns)
        base_url = (base_tag.text or "").strip() if base_tag is not None else ""

        for period in root.findall("mpd:Period", ns):
            period_base = period.find("mpd:BaseURL", ns)
            period_base_url = (period_base.text or "").strip() if period_base is not None else base_url

            for adapt_set in period.findall("mpd:AdaptationSet", ns):
                mime = adapt_set.get("mimeType", "")
                if "audio" not in mime:
                    continue

                # DRM info
                encrypted = False
                pssh_wv = None
                pssh_pr = None
                kid = None

                for cp in adapt_set.findall("mpd:ContentProtection", ns):
                    scheme = cp.get("schemeIdUri", "").lower()
                    default_kid = (
                        cp.get("default_KID")
                        or cp.get("{urn:mpeg:cenc:2013}default_KID")
                    )
                    if default_kid:
                        kid = uuid.UUID(default_kid).hex

                    if "edef8ba9" in scheme:  # Widevine
                        encrypted = True
                        pssh_elem = cp.find("{urn:mpeg:cenc:2013}pssh")
                        if pssh_elem is not None and pssh_elem.text:
                            pssh_wv = pssh_elem.text.strip()

                    elif "9a04f079" in scheme:  # PlayReady
                        encrypted = True
                        pro_elem = cp.find("{urn:microsoft:playready}pro")
                        if pro_elem is not None and pro_elem.text:
                            pssh_pr = pro_elem.text.strip()
                        else:
                            pr_pssh_elem = cp.find("{urn:mpeg:cenc:2013}pssh")
                            if pr_pssh_elem is not None and pr_pssh_elem.text:
                                pssh_pr = pr_pssh_elem.text.strip()

                # Language info
                lang_code = adapt_set.get("lang", "und")

                # Extra metadata
                extra_info: dict = {}
                for suppl in adapt_set.findall("mpd:SupplementalProperty", ns):
                    sval = suppl.get("value", "")
                    sscheme = suppl.get("schemeIdUri", "")
                    if "audioTrackId" in sscheme or "audioTrackId" in sval:
                        extra_info["audioTrackId"] = sval
                    if "audioTrackSubtype" in sscheme:
                        extra_info["audioTrackSubtype"] = sval
                for acc in adapt_set.findall("mpd:Accessibility", ns):
                    scheme = acc.get("schemeIdUri", "")
                    if "description" in scheme.lower():
                        extra_info["audioTrackSubtype"] = "descriptive"

                # Representations
                for rep in adapt_set.findall("mpd:Representation", ns):
                    rep_id = rep.get("id", "")
                    codec_raw = rep.get("codecs") or adapt_set.get("codecs") or ""
                    bandwidth = int(rep.get("bandwidth") or 0)

                    # Parse channels — must handle multiple schemeIdUri formats:
                    #   urn:mpeg:dash:23003:3:audio_channel_configuration — plain int (2, 6, 8)
                    #   urn:dolby:dash:audio_channel_configuration:2011   — hex bitmask (F801=5.1, FF01=7.1, A000=2.0)
                    _DOLBY_CH_MAP = {
                        "F801": 6,  # 5.1
                        "FA01": 6,  # 5.1 with centre/LFE
                        "FF01": 8,  # 7.1
                        "A000": 2,  # 2.0 stereo
                        "4000": 1,  # mono
                        "F800": 6,  # 5.1 variant
                        "FE01": 8,  # 7.1 variant
                    }

                    channels_elem = rep.find("mpd:AudioChannelConfiguration", ns)
                    if channels_elem is None:
                        channels_elem = adapt_set.find("mpd:AudioChannelConfiguration", ns)
                    channels = None
                    if channels_elem is not None:
                        ch_scheme = channels_elem.get("schemeIdUri", "")
                        ch_value = (channels_elem.get("value") or "").strip()
                        if "dolby" in ch_scheme.lower():
                            # Dolby hex bitmask → channel count
                            channels = _DOLBY_CH_MAP.get(ch_value.upper())
                            if channels is None and ch_value:
                                # Count set bits in lower byte as approximation
                                try:
                                    bits = int(ch_value, 16)
                                    channels = bin(bits).count("1") or None
                                except ValueError:
                                    pass
                        else:
                            # MPEG-4 / plain integer
                            try:
                                channels = int(ch_value)
                            except (ValueError, TypeError):
                                pass

                    rep_base_elem = rep.find("mpd:BaseURL", ns)
                    if rep_base_elem is not None and rep_base_elem.text:
                        seg_url = (rep_base_elem.text or "").strip()
                        if not seg_url.startswith("http"):
                            seg_url = period_base_url.rstrip("/") + "/" + seg_url.lstrip("/")
                    else:
                        seg_url = url  # use the MPD URL as fallback

                    track = AudioTrack(
                        id_=rep_id,
                        source=self.service_tag,
                        url=seg_url,
                        codec=self._map_codec(codec_raw),
                        language=lang_code,
                        bitrate=bandwidth,
                        channels=channels,
                        encrypted=encrypted,
                        pssh=pssh_wv,
                        pr_pssh=pssh_pr,
                        kid=kid,
                        extra={
                            **extra_info,
                            "session_handoff_token": session_handoff_token,
                            "mpd_url": url,  # Store MPD URL for N_m3u8DL-RE
                        },
                        descriptor=Track.Descriptor.MPD,
                    )
                    audio_tracks.append(track)

        return Tracks(audio_tracks)

    @staticmethod
    def _map_codec(raw: str) -> str:
        """Map raw MPD codec string to human-readable label."""
        if not raw:
            return "AAC"
        r = raw.lower().strip()
        
        # E-AC3 / Dolby Digital Plus (includes Atmos)
        if r.startswith("ec-3") or r.startswith("eac"):
            return "EAC3"
        
        # AC3 / Dolby Digital
        if r.startswith("ac-3") or r.startswith("ac3"):
            return "DD"
        
        # AAC variants
        if r.startswith("mp4a"):
            # mp4a.40.2 = AAC-LC, mp4a.40.5 = HE-AAC
            if ".40.5" in r or ".40.29" in r:
                return "HE-AAC"
            return "AAC"
        if r.startswith("aac"):
            return "AAC"
        
        # Opus
        if r.startswith("opus"):
            return "OPUS"
        
        # Vorbis
        if r.startswith("vorbis") or r.startswith("ogg"):
            return "VORBIS"
        
        # DTS
        if r.startswith("dts") or r.startswith("dtsc") or r.startswith("dtse") or r.startswith("dtsh"):
            return "DTS"
        
        # FLAC
        if r.startswith("flac"):
            return "FLAC"
        
        # Fallback: return uppercase
        return raw.upper()

    # ── Manifest ────────────────────────────────────────────────────────────

    def get_manifest(
        self,
        title: Title,
        video_codec: str,
        bitrate_mode: str,
        quality: str,
        hdr: Optional[str],
        ignore_errors: bool = False,
    ) -> dict:
        """Request a playback manifest from Amazon."""
        self.playbackEnvelope = self._get_playback_envelope(title)
        if not self.playbackEnvelope:
            if ignore_errors:
                return {}
            raise RuntimeError("Could not get playbackEnvelope")

        if bitrate_mode in ("CVBR+CBR", "CVBR,CBR"):
            bitrateAdaptations = ["CVBR", "CBR"]
        else:
            bitrateAdaptations = [bitrate_mode]

        hdr_str = self.VIDEO_RANGE_MAP.get(hdr or "SDR", "None")
        max_res = "2160p" if quality == "UHD" else "1080p" if quality == "HD" else "480p"
        hdcp = "2.2" if quality == "UHD" else "1.4"
        drm_type = "PlayReady" if self.playready else "Widevine"

        data_dict = {
            "globalParameters": {
                "deviceCapabilityFamily": "WebPlayer",
                "playbackEnvelope": self.playbackEnvelope,
                "capabilityDiscriminators": {
                    "operatingSystem": {"name": "Windows", "version": "10.0"},
                    "middleware": {"name": "EdgeNext", "version": "136.0.0.0"},
                    "nativeApplication": {"name": "EdgeNext", "version": "136.0.0.0"},
                    "hfrControlMode": "Legacy",
                    "displayResolution": {"height": 2304, "width": 4096},
                },
            },
            "auditPingsRequest": {},
            "playbackDataRequest": {},
            "timedTextUrlsRequest": {"supportedTimedTextFormats": ["TTMLv2", "DFXP"]},
            "trickplayUrlsRequest": {},
            "transitionTimecodesRequest": {},
            "vodPlaybackUrlsRequest": {
                "device": {
                    "hdcpLevel": hdcp,
                    "maxVideoResolution": max_res,
                    "supportedStreamingTechnologies": ["DASH"],
                    "streamingTechnologies": {
                        "DASH": {
                            "bitrateAdaptations": bitrateAdaptations,
                            "codecs": [video_codec],
                            "drmKeyScheme": "SingleKey",
                            "drmType": drm_type,
                            "dynamicRangeFormats": hdr_str,
                            "fragmentRepresentations": ["ByteOffsetRange"],
                            "frameRates": ["Standard"],
                            "stitchType": "MultiPeriod",
                            "segmentInfoType": "Base",
                            "timedTextRepresentations": [
                                "NotInManifestNorStream",
                                "SeparateStreamInManifest",
                            ],
                            "trickplayRepresentations": ["NotInManifestNorStream"],
                            "variableAspectRatio": "supported",
                        }
                    },
                    "displayWidth": 4096,
                    "displayHeight": 2304,
                },
                "ads": {"sitePageUrl": "", "gdpr": {"enabled": "false", "consentMap": {}}},
                "playbackCustomizations": {},
                "playbackSettingsRequest": {
                    "firmware": "UNKNOWN",
                    "playerType": self.player,
                    "responseFormatVersion": "1.0.0",
                    "titleId": title.id,
                },
            },
            "vodXrayMetadataRequest": {
                "xrayDeviceClass": "normal",
                "xrayPlaybackMode": "playback",
                "xrayToken": "XRAY_WEB_2023_V2",
            },
        }

        try:
            res = self.session.post(
                url=self.endpoints["playback"],
                params={
                    "deviceID": self.device_id,
                    "deviceTypeID": self.device["device_type"],
                    "gascEnabled": str(self.pv).lower(),
                    "marketplaceID": self.region["marketplace_id"],
                    "uxLocale": "en_EN",
                    "firmware": "1",
                    "titleId": title.id,
                    "nerid": self.generate_nerid(),
                },
                data=json.dumps(data_dict),
                headers={"Content-Type": "application/json"},
                timeout=30,
            )
        except Exception as e:
            if ignore_errors:
                return {}
            raise RuntimeError(f"Manifest request failed: {e}")

        try:
            manifest = res.json()
        except Exception:
            if ignore_errors:
                return {}
            raise RuntimeError(f"Amazon returned invalid JSON: {res.text[:200]}")

        if "error" in manifest.get("vodPlaybackUrls", {}):
            if ignore_errors:
                return {}
            msg = manifest["vodPlaybackUrls"]["error"].get("message", "Unknown error")
            raise RuntimeError(f"Amazon manifest error: {msg}")

        return manifest

    def _get_playback_envelope(self, title: Title) -> Optional[str]:
        """Get the playbackEnvelope for a title (needed for each request)."""
        try:
            res = self.session.get(
                url=self.endpoints["metadata"],
                params={
                    "metadataToEnrich": json.dumps({
                        "placement": "HOVER",
                        "playback": "true",
                        "preroll": "true",
                        "trailer": "true",
                        "watchlist": "true",
                    }),
                    "titleIDsToEnrich": json.dumps([title.id]),
                },
                headers={"x-requested-with": "XMLHttpRequest"},
                timeout=20,
            )
            if not res.ok:
                self.log.warning(f"Cannot get playbackEnvelope: {res.status_code}")
                return None

            data = res.json()
            enrichments = data.get("enrichments", {}).get(title.id, {})

            cues = enrichments.get("entitlementCues", {})
            if cues.get("focusMessage", {}).get("message") == "Watch with a free Prime trial":
                self.log.error("Cookies are not subscribed to Prime Video!")
                return None

            try:
                return (
                    enrichments["playbackActions"][0]
                    ["playbackExperienceMetadata"]["playbackEnvelope"]
                )
            except (KeyError, IndexError):
                pass

            try:
                return enrichments["prerollsEnvelope"]["playbackEnvelope"]
            except (KeyError, IndexError):
                pass

            self.log.warning("Could not find playbackEnvelope in enrichment data")
            return None

        except Exception as e:
            self.log.warning(f"playbackEnvelope error: {e}")
            return None

    # ── License ─────────────────────────────────────────────────────────────

    def license(self, challenge: bytes, title: Title = None, track: AudioTrack = None, **kwargs) -> Optional[bytes]:
        """Request a DRM license and return raw license bytes."""
        if not title or not self.playbackEnvelope:
            self.log.error("Cannot get license: missing title or playbackEnvelope")
            return None

        sht = None
        if track and isinstance(track.extra, dict):
            sht = track.extra.get("session_handoff_token")

        req_data: dict = {
            "playbackEnvelope": self.playbackEnvelope,
        }

        if self.playready:
            endpoint_key = "licence_pr"
            result_key = "playReadyLicense"
            req_data["licenseChallenge"] = base64.b64encode(challenge).decode()
        else:
            endpoint_key = "licence"
            result_key = "widevineLicense"
            req_data["includeHdcpTestKey"] = True
            req_data["licenseChallenge"] = base64.b64encode(challenge).decode()

        if sht:
            req_data["sessionHandoffToken"] = sht

        title_id = title.id if title else ""

        try:
            res = self.session.post(
                url=self.endpoints[endpoint_key],
                params={
                    "deviceID": self.device_id,
                    "deviceTypeID": self.device["device_type"],
                    "gascEnabled": str(self.pv).lower(),
                    "marketplaceID": self.region["marketplace_id"],
                    "uxLocale": "en_EN",
                    "firmware": "1",
                    "titleId": title_id,
                    "nerid": self.generate_nerid(),
                },
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                data=json.dumps(req_data),
                timeout=30,
            )
            res.raise_for_status()
            resp_data = res.json()

            if "errorsByResource" in resp_data:
                err = resp_data["errorsByResource"]
                code = err.get("errorCode") or err.get("type") or "Unknown"
                if code == "PRS.NoRights.AnonymizerIP":
                    self.log.error("Amazon detected VPN/Proxy. License refused.")
                else:
                    self.log.error(f"Amazon license error: [{code}]")
                return None

            lic_b64 = resp_data[result_key]["license"]
            return base64.b64decode(lic_b64)

        except Exception as e:
            self.log.error(f"License request failed: {e}")
            return None

    # ── Helpers ─────────────────────────────────────────────────────────────

    def choose_manifest(self, manifest: dict, cdn: Optional[str] = None) -> Optional[dict]:
        """Pick a CDN manifest from available urlSets."""
        if not manifest or "vodPlaybackUrls" not in manifest:
            return None
        url_sets = (
            manifest.get("vodPlaybackUrls", {})
            .get("result", {})
            .get("playbackUrls", {})
            .get("urlSets", [])
        )
        if not url_sets:
            return None
        if cdn:
            cdn_lower = cdn.lower()
            match = next(
                (x for x in url_sets if x.get("cdn", "").lower() == cdn_lower),
                None,
            )
            if match:
                return match
        return random.choice(url_sets)

    @staticmethod
    def generate_nerid(length: int = 24) -> str:
        chars = string.ascii_letters + string.digits
        return "".join(secrets.choice(chars) for _ in range(length))

    @staticmethod
    def clean_mpd_url(mpd_url: str, optimise: bool = False) -> str:
        if optimise:
            return mpd_url.replace("~", "") + "?encoding=segmentBase"
        m = re.match(r"(https?://.*/)d.?/.*~/(.*)", mpd_url)
        if m:
            mpd_url = "".join(m.groups())
        else:
            try:
                parts = re.split(r"(?i)(/)", mpd_url)
                mpd_url = "".join(parts[:5] + parts[9:])
            except IndexError:
                pass
        return mpd_url
