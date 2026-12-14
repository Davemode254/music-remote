# Music Lid 1.5: features

Keep YouTube Music (in Brave) playing with your Windows laptop lid closed, and control it from your phone.

## Works with
- Spotify, YouTube, noise videos and other players that show up in Windows media controls
- Brave, Chrome, Edge, Firefox and most browsers, with no extension
- Pick a source or leave it on Auto
- Lists open players (YouTube Music, YouTube, Spotify, Apple Music), even when paused. Click a YouTube Music tab to control it; click other tabs to open them
- The Brave extension is optional: it adds the YouTube Music Up next list
- The volume slider sets the laptop volume

## Lid and sleep timer
- **Keep playing:** close the lid and the music continues.
- **Sleep timer:** the countdown starts when the lid closes. Choose 15, 30, 45, 60 or your own number of minutes (up to 600).
- **After the timer:** the music stops, and the laptop sleeps if the box is ticked.
- **Off:** your normal lid setting comes back. Closing the app does this too.
- Opening the lid resets the countdown.

## Player (phone or laptop browser)
- With several YouTube Music tabs open, follows the one that is playing
- Artwork, song title and artist
- Play/pause, next, previous
- Song position slider and volume slider
- "Up next" list: tap a song to play it
- Glass design with adjustable colour, blur and frost

## Video
- Plays at the top of the player, in place of the cover
- Lid, sleep timer and glass options are behind the settings wheel
- Click a YouTube or YouTube Music entry to watch it in the player (follows the tab; Sound here plays audio from the player and mutes the tab)
- Double-click to open the tab

## Connecting
- Same Wi-Fi or phone hotspot
- Tailscale (on both devices), from anywhere with internet
- HTTPS through Tailscale Serve
- Long private key, separate extension secret, this computer only by default
- Tray option to replace the phone key

## Windows tray
- Starts by itself when Brave opens (after you run it once)
- A toolbar button opens the player
- Runs as an icon near the clock, with no window to close by mistake
- Right-click to open the player, see the phone address, change lid mode, start with Windows or quit

## Setup
1. Install Python for Windows. Then run `pip install pystray pillow pycaw winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams`.
2. Unzip the whole folder somewhere permanent.
3. Double-click `MusicRemote.pyw`.
4. In Brave, open `brave://extensions`, turn on Developer mode, click **Load unpacked** and choose `MusicRemoteExtension`.
5. Refresh YouTube Music, then right-click the tray icon to open the player or see the phone address.

If Windows Firewall asks, allow Private networks.

## Limits
- A closed lid means the screen is off. With the lid open and the laptop locked, Windows shows its own basic media buttons.
- The timer cannot detect when you fall asleep.
- A sleeping laptop cannot be reached from the phone.
- Do not put a running laptop in a bag or under bedding, because it can overheat.
- YouTube Music page changes can break the player buttons.
- Not yet tested on Windows.

## older-versions
`MusicLid.pyw` and `MusicLid.bat` are earlier lid-only tools. Do not run them alongside `MusicRemote.pyw`.
