"""Readable names for the apps whose bundle id reads badly."""

KNOWN = {
    "com.google.ios.youtube": "YouTube",
    "com.burbn.instagram": "Instagram",
    "com.apple.mobilesms": "Messages",
    "com.apple.mobilesafari": "Safari",
    "com.apple.incallservice": "Phone",
    "com.google.chrome.ios": "Chrome",
    "com.google.chrome": "Chrome",
    "com.spotify.client": "Spotify",
    "net.whatsapp.whatsapp": "WhatsApp",
    "com.facebook.messenger": "Messenger",
    "com.google.gmail": "Gmail",
    "com.google.maps": "Google Maps",
    "com.apple.camera": "Camera",
    "com.apple.mobilemail": "Mail",
    "com.apple.mail": "Mail",
    "com.apple.mobilenotes": "Notes",
    "com.apple.mobileslideshow": "Photos",
    "com.apple.mobiletimer": "Clock",
    "com.mitchellh.ghostty": "Ghostty",
    "com.tinyspeck.chatlyio": "Slack",
    "ph.telegra.telegraph": "Telegram",
    "com.zhiliaoapp.musically": "TikTok",
    "com.atebits.tweetie2": "X",
    "com.reddit.reddit": "Reddit",
    "com.anthropic.claude": "Claude",
    "com.apple.findmy": "Find My",
    "com.apple.preferences": "Settings",
    "com.apple.systempreferences": "System Settings",
    "com.apple.screensharing": "Screen Sharing",
    "com.apple.mobilephone": "Phone",
    "com.apple.appstore": "App Store",
    "notion.id": "Notion",
    "notion.calendar.id": "Notion Calendar",
    "cerca.com.app": "Cerca",
    "io.tailscale.ipn.ios": "Tailscale",
    "com.garmin.connect.mobile": "Garmin Connect",
    "com.ebay.iphone": "eBay",
    "com.scottharvey.screenzenapp.ios": "ScreenZen",
    "com.cron.electron": "Notion Calendar",
    "com.microsoft.vscode": "VS Code",
    "com.anthropic.claudefordesktop": "Claude",
    "app.getmoshi.ios": "Moshi",
    "dev.herdr.app": "Herdr",
    "live.carson.app": "Carson",
    "com.strava.stravaride": "Strava",
    "com.ubercab.ubereats": "Uber Eats",
    "com.ubercab.uberclient": "Uber",
    "com.duosecurity.duomobile": "Duo Mobile",
    "com.yazam.passenger": "Empower",
    "cz.bioport.settleup7": "Settle Up",
    "info.mta.mymta": "MTA",
    "com.mta.mobileapp": "MTA TrainTime",
    "de.komoot.berlinbikeapp": "Komoot",
    "social.social-lite": "SocialLite",
    "com.citibikenyc.citibike": "Citi Bike",
    "org.bloomberg.connects.docent": "Bloomberg Connects",
}

# A Chrome web app's id comes from its start URL, so it is the same on every machine.
WEB_APPS = {
    "agimnkijcaahngcdmfeangaknmldooml": "YouTube (PWA)",
    "akpamiohjfcnimfljfndmaldlcfphjmp": "Instagram (PWA)",
    "apmdllilnigbofopeodengghogjmoafp": "LinkedIn (PWA)",
    "hgkihejciilgdpmmojeajdlkckcmnggk": "LinkedIn (PWA)",
    "ohghonlafcimfigiajnmhdklcbjlbfda": "LinkedIn (PWA)",
    "lodlkdfmihgonocnmddehnfgiljnadcf": "X (PWA)",
    "poadcdkbdcdhpalbemobhgmmkoldoiej": "X (PWA)",
    "gfgbgjphjkdhefmnmbhogcpckgpapbag": "Snapchat (PWA)",
    "hjfgondjandamiffjejcmcnbdpcpkbpd": "Messenger (PWA)",
    "kippjfofjhjlffjecoapiogbkgbpmgej": "Messenger (PWA)",
    "kpfeiefnagdndcpdgnaompdkfenghibf": "GroupMe (PWA)",
    "mnhkaebcjjhencmpkapnbdaogjamfbcj": "Google Maps (PWA)",
    "edanbjnaiofggfmimiidpfmhggkbokck": "Google Translate (PWA)",
    "jbeoliebicnmljhmdbbdeljdpjbfollk": "Google Contacts (PWA)",
    "pmcngklofgngifnoceehmchjlildnhkj": "Google Contacts (PWA)",
    "gpbngfpopffohncaippekkbcbfbkhedf": "WordReference (PWA)",
    "jhcpobfgkhiacbheibcoilcbkoklmddb": "WordReference (PWA)",
}
WEB_APP = "com.google.chrome.app."
GENERIC = {
    "app",
    "beta",
    "client",
    "id",
    "ios",
    "iphone",
    "main",
    "mobile",
    "prod",
    "production",
    "release",
}


def app_name(bundle: str) -> str:
    lower = bundle.lower()
    if lower.startswith(WEB_APP):
        return WEB_APPS.get(lower.removeprefix(WEB_APP), "Chrome App")
    if lower in KNOWN:
        return KNOWN[lower]
    # "com.airbnb.app" is named by the part before its generic ending.
    parts = [part for part in bundle.split(".") if part]
    while len(parts) > 2 and parts[-1].lower() in GENERIC:
        parts.pop()
    last = parts[-1] if parts else bundle
    return last[:1].upper() + last[1:]
