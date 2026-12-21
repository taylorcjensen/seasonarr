"""Require a chain from an explicit grab to one unchanged file.

Tag membership grants permission to look for content, not ownership of a file.
Arr history is evidence, not a transaction log: ambiguous chains are discarded.
"""

from datetime import datetime

from .api import positive
from .state import Receipt, digest


def approved(release, parent, episode):
    if not (
        release.get("approved") is True
        and release.get("downloadAllowed") is True
        and release.get("rejected") is False
        and release.get("temporarilyRejected") is False
        and release.get("rejections") == []
        and positive(release.get("indexerId"))
        and release.get("guid")
        and release.get("indexer")
    ):
        return False
    if episode is None:
        return release.get("mappedMovieId") == parent
    return (
        release.get("mappedSeriesId") == parent
        and release.get("fullSeason") is False
        and release.get("mappedSeasonNumber") == episode["seasonNumber"]
        and release.get("mappedEpisodeNumbers") == [episode["episodeNumber"]]
    )


def details(event):
    return {k.lower(): str(v) for k, v in event["data"].items()}


def applies(event, parent, episode):
    if episode:
        return event.get("seriesId") == parent and event.get("episodeId") == episode
    return event.get("movieId") == parent


def grab_signature(event):
    info = details(event)
    return digest(
        event["date"],
        info.get("guid"),
        info.get("indexer"),
        info.get("indexerid"),
        info.get("releasesource"),
    )


def confirmed_grab(before, after, parent, episode, identity, tags, release, now):
    last = max((e["id"] for e in before), default=0)
    events = [
        e
        for e in after
        if e["id"] > last and applies(e, parent, episode) and e.get("eventType") == "grabbed"
    ]
    if len(events) != 1:
        return None
    event = events[0]
    info = details(event)
    download = event.get("downloadId")
    if (
        not download
        or not positive(event["id"])
        or info.get("releasesource") != "InteractiveSearch"
        or info.get("guid") != release["guid"]
        or info.get("indexer") != release["indexer"]
        or ("indexerid" in info and info["indexerid"] != str(release["indexerId"]))
        # A yearly re-grab can reuse a torrent hash. Only new events are relevant.
        or any(
            e.get("downloadId") == download
            and e["id"] > last
            and (not applies(e, parent, episode) or e["id"] < event["id"])
            for e in after
        )
    ):
        return None
    # GUIDs can contain indexer credentials. Keep only digests.
    return Receipt(
        identity,
        sorted(tags),
        event["id"],
        digest(download),
        grab_signature(event),
        now.isoformat(),
    )


def proof(receipt, history, parent, episode, file):
    chain = [
        e
        for e in history
        if e["id"] >= receipt.grab
        and applies(e, parent, episode)
        and e.get("eventType")
        in (
            "grabbed",
            "downloadFolderImported",
            "downloadFailed",
            "movieFileDeleted",
            "episodeFileDeleted",
        )
    ]
    if len(chain) != 2:
        return None
    grab, imported = sorted(chain, key=lambda e: e["id"])
    if (
        grab["id"] != receipt.grab
        or grab.get("eventType") != "grabbed"
        or imported.get("eventType") != "downloadFolderImported"
        or not grab.get("downloadId")
        or digest(grab["downloadId"]) != receipt.download
        or grab_signature(grab) != receipt.release
        or imported.get("downloadId") != grab["downloadId"]
        or any(
            e["id"] >= receipt.grab
            and e.get("downloadId") == grab["downloadId"]
            and not applies(e, parent, episode)
            for e in history
        )
    ):
        return None
    info = details(imported)
    if (
        file.get("seriesId" if episode else "movieId") != parent
        or not positive(file.get("size"))
        or not positive(file.get("id"))
        or not file.get("path")
        or not file.get("dateAdded")
        or info.get("fileid") != str(file["id"])
        or info.get("importedpath") != file["path"]
        or info.get("size") != str(file["size"])
    ):
        return None
    stamp = digest(file["id"], file["path"], file["size"], file["dateAdded"], imported["id"])
    if receipt.file is not None and receipt.file != stamp:
        return None
    return stamp


def eligible_episode(episode, now):
    if not episode.get("airDateUtc") or episode.get("monitored") is not True:
        return False
    return datetime.fromisoformat(episode["airDateUtc"]) <= now
