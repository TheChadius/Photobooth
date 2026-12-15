How hard would it be to build out a photo booth for nye party? I could probably source a touch screen display and a moderate resolution webcam. I would run off a rasperry pi. I have a 4. Probably run a python app. I would need a preview, the ability to preprocess filters and frames, countdown and capture then connect to a network photo printer and maybe local storage

Building a Raspberry Pi 4 photo booth for a New Year's Eve party is a straightforward weekend project—roughly 3 to 6 hours for the software and another couple of hours for a simple enclosure/stand. Given that it is mid-December, you have plenty of time before December 31 to get it dialed in and tested.

Since you already have the Pi 4 and plan to write it in Python, you can bypass bloated web frameworks and build a snappy, deterministic local kiosk.

1. Architecture & Python Stack
For a Pi 4, keeping the GUI and image pipeline lightweight ensures the live preview stays smooth (24–30 fps) without dropping frames during countdowns:

Camera & Image Processing (opencv-python + Pillow): OpenCV (cv2.VideoCapture) handles the live webcam feed, color-grading LUTs/filters (sepia, high-contrast B&W, party tints), and countdown overlays. Pillow (PIL) is cleaner for compositing transparent PNG NYE frames/borders and text onto the final high-res capture.

Touchscreen UI (Kivy or Pygame): Both run smoothly on Raspberry Pi OS without heavy browser overhead and make full-screen touch buttons (filter toggles, "Start" trigger) easy to wire up. Tkinter also works if you want zero extra UI dependencies, though custom styling for large touch targets takes a bit more boilerplate.

Local Storage: Save both the raw capture and the composited/framed final image to a timestamped folder on the SD card or a mounted USB thumb drive (shutil / cv2.imwrite).

2. Hardware Bottlenecks & Practical Gotchas
Webcam Resolution vs. Preview Framerate: A moderate-resolution USB webcam (1080p) works well, but USB webcams often default to uncompressed YUYV at 5–10 fps at full resolution. Force MJPEG compression in OpenCV (cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))) to keep the live preview fluid, or run the preview at 720p and switch to 1080p right before snapping the photo.

Network Photo Printer Integration: This is usually the trickiest part of a Linux photo booth build.

CUPS + pycups: If your network printer supports IPP/AirPrint or has Linux drivers, add it via CUPS (localhost:631) and send print jobs directly from Python using conn.printFile().

Dye-Sub vs. Inkjet: Standard home inkjet printers take 45–90 seconds per 4x6 photo, which creates a bottleneck at a 50-person party. If you are sourcing a dedicated photo printer (like a Canon SELPHY CP1500), verify IPP network printing works cleanly from Linux before the party, and queue print jobs asynchronously in a background Python threading.Thread so the booth immediately resets for the next group.

Lighting Matters More Than Sensor Megapixels: Indoors at an evening NYE party, moderate webcams get grainy and blurry fast due to slow shutter speeds. Mounting a cheap USB ring light or diffused LED panel right above the webcam will make a $30 webcam look dramatically sharper.

Power & Kiosk Mode: A touchscreen plus a webcam plus a ring light can push a Pi 4's USB power limits. Power the screen separately if possible, use an official 5.1V/3A USB-C supply for the Pi, and disable screen blanking (xset s off -dpms) so the booth doesn't go to sleep mid-party.

Suggested Build Order
Day 1 (Core Loop): Get OpenCV capturing MJPEG video, overlaying a transparent PNG NYE frame, running a 3-2-1 countdown, and saving to disk.

Day 2 (Touch UI & Filters): Wrap the feed in a full-screen Kivy or Pygame interface with large touch buttons for 3–4 filters/frames and a "Print / Retake" confirmation screen.

Day 3 (Printer & Enclosure): Configure CUPS network printing on a background thread and mount the screen, Pi, and light onto a stable stand or tabletop housing.

Do you already have a specific network printer in mind, or are you still deciding on the touchscreen and camera?

My parents have a similar printer to me. I have a mg5420. Theirs might not be the exact same model but definitely in the same family. Itd be nice to just use the existing

Using your Canon PIXMA MG5420 (and your parents' similar PIXMA model) is a smart move—you can test the entire setup at home first and deploy it at their place with minimal reconfiguration.

1. Driver & Network Setup on the Pi 4
The MG5400/MG5500/MG5600/MG6400 family predates driverless IPP Everywhere, and Canon's official Linux drivers (cnijfilter) are compiled for x86/x86_64 rather than ARM. On a Raspberry Pi 4, Gutenprint is the reliable way to run them:

Install CUPS and Gutenprint:

Bash
sudo apt update && sudo apt install -y cups printer-driver-gutenprint python3-cups
sudo usermod -aG lpadmin $USER
Add the Network Printer:

If you use Port 9100 (AppSocket/HP JetDirect) via socket://<PRINTER_IP>:9100, CUPS won't need to rely on Avahi/mDNS discovery if the party Wi-Fi isolates multicast traffic—just assign the printer a static IP or DHCP reservation on the router first.

Select Canon → Canon PIXMA MG5420 (Gutenprint). Even if your parents' printer is an adjacent model in the same 5-ink PIXMA series (like an MG5520 or MG6420), the MG5420 Gutenprint backend generally drives it cleanly, or you can pick their exact model from the same Gutenprint list.

Set Default Media & Borderless Options:

In CUPS (http://localhost:631), set the default media size to 4x6 (4x6 or Postcard), media type to Photo Paper Plus Glossy II (or match the paper stock you load), and enable Borderless printing so your NYE frames fill the entire card without white margins.

2. Practical Party-Night Tweaks for a PIXMA Inkjet
Because the MG5420 is a thermal inkjet rather than a dye-sub printer, a few operational adjustments will keep it from jamming or stalling mid-party:

Print Speed & Queue Management: A borderless 4x6 high-quality photo on an MG5420 takes roughly 45–60 seconds. In your Python app, decouple the print button from the camera loop using threading.Thread or queue.Queue so guests can immediately snap the next photo while the printer works through its buffer.

Paper Capacity & Auto-Power-On: The bottom photo cassette holds about 20 sheets of 4x6 photo paper. Enable Auto Power On in the printer's Device Settings menu so the printer wakes up automatically whenever CUPS sends a job over the network, rather than going into deep sleep and dropping the first print.

Color & Contrast Compensation: Gutenprint's default Canon curves sometimes print slightly dark or magenta-heavy on glossy stock. Run two or three test prints on the actual 4x6 paper stock you plan to use and tweak your Pillow/OpenCV brightness/gamma curve (+10–15% brightness lift) in code rather than fighting CUPS color profiles.

Ink & Waste Pad Check: Make sure you have spare PGI-250 / CLI-251 cartridges (especially CLI-251 Cyan, Magenta, and Yellow, which drain fastest on borderless 4x6 prints) on hand for the night.

3. Minimal Python Print Hook (pycups)
Once the printer is named (e.g., Canon_MG5420) in CUPS, sending a framed 4x6 image (1800×1200 px at 300 DPI) from a background worker thread takes just a few lines:

Python
import cups

def send_to_printer(image_path: str, printer_name: str = "Canon_MG5420"):
    conn = cups.Connection()
    options = {
        "PageSize": "4x6",
        "MediaType": "GlossyPaper",
        "StpBorderless": "True",
        "fit-to-page": "True",
    }
    job_id = conn.printFile(printer_name, image_path, "NYE_PhotoBooth", options)
    return job_id
Do you want to put together a starter Python script (Kivy or Pygame + OpenCV + Pillow + background CUPS queue) to test against your MG5420?

Would this work?

Yes, it will work well—with one specific wiring quirk you need to account for on a Raspberry Pi 4.

Why It Fits
Size & Mounting: A 15.6" 1080p screen with standard VESA mounting holes and a kickstand is ideal for a party booth—large enough for groups to frame themselves easily and straightforward to bolt onto a stand or enclosure.

Plug-and-Play Linux Touch: Standard 10-point capacitive USB-C portable monitors typically use generic USB HID multi-touch controllers, which Raspberry Pi OS recognizes out of the box without custom drivers.

The Wiring & Power Catch on a Pi 4
Look closely at the note at the bottom of the listing: "Touchscreen works via USB-C ONLY (Not supported over HDMI)".

Because the Raspberry Pi 4 outputs video over micro-HDMI (and its USB-C port is power-input only, not DisplayPort Alt-Mode), you cannot run single-cable USB-C video + touch. Instead, you will run a two-cable setup:

Video: Micro-HDMI (Pi 4) 
→
→ Mini-HDMI or HDMI (Monitor).

Touch & Power: USB-A (Pi 4) 
→
→ USB-C data/touch port on the monitor, plus the included wall charger plugged into the monitor's dedicated USB-C power port.

Two Quick Things to Verify Before Party Night
Separate Power: Power the monitor with its own included wall adapter rather than drawing panel backlight power from the Pi 4's USB-A port, or the Pi will brown out under load.

Touch Orientation: If the touch coordinates feel offset or inverted when rotated or scaled on Raspberry Pi OS, you can map the USB touch input device directly to the HDMI display in Raspberry Pi OS's Screen Configuration tool (arandr / Wayland display settings) in about 30 seconds.

But it would need touch and power to run through the usbc. So that would be a complicated setup if i cant run power through the pi

That's a fair catch. Portable monitors like that have two USB-C ports, not one:

Port 1 (Power-only USB-C): Takes the included wall charger to run the backlight and panel.

Port 2 (Data / Full-feature USB-C): Connects to a Pi 4 USB-A port to carry touch data back to the Pi—and because the monitor is already powered by Port 1, it doesn't draw backlight power from the Pi.

Port 3 (Mini-HDMI): Connects to the Pi 4's micro-HDMI port for video.

You still end up with three cables going into the side of the monitor (HDMI, USB-A-to-C for touch, and USB-C power), which is functional but messy for a party setup.

Cleaner Two-Cable Alternatives
If you want to eliminate the extra power brick and cable clutter, two options avoid that setup completely:

GPIO / DSI Touchscreen (e.g., Official Raspberry Pi 7" Touch Display or 10.1" DSI equivalent): Connects directly to the Pi's ribbon cable port and pulls 5V power off the GPIO pins—zero external HDMI or USB touch cables, and it mounts cleanly into a tabletop enclosure. (7" is a bit small for big group shots, though 10.1" DSI screens hit a nice sweet spot.)

HDMI Monitor with Dedicated Micro-USB Touch Port (e.g., Waveshare / Elecrow 10.1"–15.6" Pi touchscreens): These are designed specifically for Raspberry Pi, so they come with a standard USB-A-to-Micro-USB touch cable, a rear mounting bracket for the Pi 4 itself, and barrel/USB-C power that can often pass power straight to the Pi—leaving you with just one wall plug for the whole rig.

If you stick with the 15.6" GWSGUT screen, it will still work out of the box—you'll just want to tape or zip-tie the three side cables down behind the stand so guests don't snag them.

If i run the usb for full feature and usb for power would that have issues

Running both USB-C ports simultaneously—one for power from a wall adapter and the other to the Raspberry Pi 4 for touch data—is standard operation and generally causes no issues. Portable monitors are designed for this setup because many host devices (like desktop GPUs, game consoles, and single-board computers) send video over HDMI without carrying power or touch data over the same cable.

How the Monitor Handles Both Connections
Power Negotiation: The dedicated power-in USB-C port takes priority to drive the LCD backlight and internal controller, meaning the monitor will not pull heavy current from the Pi 4's USB-A port.

Data Routing: The full-feature USB-C port drops its video/power role and acts strictly as a standard USB 2.0 HID (Human Interface Device) connection for the capacitive touch digitizer.

Audio Note: Because HDMI also carries audio, Raspberry Pi OS may try to route system audio to the monitor's tiny built-in speakers, which increases the monitor's peak power draw. Keeping the monitor's volume muted (or setting Pi audio output to off) prevents minor voltage dips if the included wall brick is modest.

One Small Boot-Order Quirk to Avoid
If the Raspberry Pi 4 boots up before the monitor is powered on, Raspberry Pi OS can occasionally fail to detect the HDMI resolution properly or miss the USB touch enumeration.

Plug the monitor's wall adapter into the same power strip as the Pi 4. Flipping one switch powers both simultaneously so the monitor's EDID (display profile) and USB touch controller are ready before the Pi finishes booting.

Test the touch-to-screen mapping: Once booted, tap all four corners of the screen. If the cursor tracks your finger accurately, the dual-USB setup is working cleanly.

Are you planning to build a small wooden or 3D-printed frame around the screen to hide the side cables, or keep it freestanding on its kickstand?

How is the touch on that screen? Its kinda generic so would it be laggy or still potentially snappy

For a photo booth—where guests tap big buttons ("Start", "Filter", "Print") rather than pinching, zooming, or drawing—this generic 15.6" monitor will feel plenty snappy.

Budget OEM portable touchscreens almost all share the same off-the-shelf capacitive digitizer ICs (usually Goodix, Ilitek, or Weida) polled at 60–100Hz over USB 2.0 HID. For simple taps, that hardware has no perceptible lag.

Where It Feels Snappy vs. Where It Can Feel Sluggish
Button Taps (Snappy): A single finger tap registers in ~15–25ms, which is indistinguishable from an iPad or high-end kiosk for triggering a countdown or toggling a filter.

Dragging / Scrolling (Slightly Behind): If you build a swipeable carousel of 20 filters, the visual frame can trail a fast finger drag by a fraction of a second—not because the digitizer is slow, but because the LCD panel's pixel response time (~14–25ms) and the Pi 4's compositor add slight visual blur. Designing your UI around large tap buttons rather than swipe-to-scroll lists bypasses this completely.

Calibration Warning: Notice the last bullet on the product image: "Require Touchscreen Calibration before first use". That is standard boilerplate for Windows Tablet PC settings. On Raspberry Pi OS (Wayland or X11), 10-point USB HID touchscreens usually map 1:1 automatically without calibration—unless you rotate the screen to portrait mode, in which case you'll run a quick coordinate matrix transform (xinput or Wayland display orientation).

Two UI Tricks to Make Any Budget Screen Feel Responsive
Immediate Visual Feedback on on_press (Not on_release): In Kivy or Pygame, trigger your button highlight and click sound the instant the finger touches down (on_press / MOUSEBUTTONDOWN). When guests get instant visual/audio feedback at 0ms, any slight UI transition delay disappears perceptually.

Oversized Touch Targets (80×80 px minimum): Budget capacitive glass sometimes loses slight accuracy right along the outer 5mm bezel edge. Keep your interactive buttons well inside the frame with generous padding.

Since the screen's listing specifically mentions a return window, you can plug it into your Pi 4 for a 5-minute tap test when it arrives—if the digitizer has dead zones or jitter, send it right back.

What aboit this for capture

The EMEET C60E 4K Webcam will work well on a Raspberry Pi 4 for a 4x6 photo booth, with a couple of practical configuration tweaks to make sure it runs reliably during a party.   
1000005966.jpg

Why It Fits a Photo Booth
Resolution & Print Sharpness: A 4x6 print at 300 DPI only requires 1800 × 1200 pixels (~2.2 MP). Capturing at 4K (3840 × 2160) gives you plenty of headroom to crop the 16:9 sensor down to a 3:2 photo aspect ratio without losing print clarity.   
1000005966.jpg

UVC Plug-and-Play: EMEET webcams use standard USB Video Class (UVC) drivers, so Raspberry Pi OS (v4l2 / OpenCV) recognizes it immediately over USB-A without needing EMEET's Windows/Mac companion software.   
1000005966.jpg

Mounting: The fold-out monitor clip sits cleanly on top of the 15.6" portable monitor bezel, and it also typically includes a standard 1/4"-20 tripod thread on the bottom if you build a small enclosure.   
1000005964.jpg
+ 1

Two Photo Booth Gotchas to Configure in Code
Lock or Disable PDAF Autofocus Before Snapping: Phase-detection autofocus (PDAF) is fast for video calls, but in dim indoor party lighting it can hunt right as someone hits the shutter or waves a prop. Once your booth is positioned at its fixed guest distance (usually 3–5 feet), lock the focus in OpenCV (cap.set(cv2.CAP_PROP_AUTOFOCUS, 0) and set a fixed CAP_PROP_FOCUS value) so every shot stays sharp without hunting.   
1000005966.jpg

Preview at 1080p MJPEG, Capture at 4K (or Stick to 1080p): Streaming uncompressed 4K over USB 2.0/3.0 to a Pi 4 will bog down your live preview framerate. Run the live preview at 1080p MJPEG (1920 × 1080) for smooth 30 fps motion, and either capture directly from that 1080p stream (which still crops cleanly to ~1620 × 1080—nearly full 300 DPI for a 4x6 print) or briefly bump the resolution to 4K right at t = 0 when the countdown hits zero.

Quick Check on Lighting & Field of View
Field of View (~73°): The C60E has a moderately wide ~73° diagonal field of view. At 3.5 to 4 feet back, it comfortably fits 3–4 people shoulder-to-shoulder, whereas larger 6–8 person groups will need to stand about 5–6 feet back.

Auto Light Correction: The built-in low-light boost helps, though it raises sensor gain (grain) in dim rooms. Pairing it with a small diffused LED fill light mounted above the screen will keep skin tones clean on glossy 4x6 paper.


1000005966.jpg
If you want, I can put together a starter Python script (OpenCV + Pillow + Kivy/Pygame + background CUPS queue for the MG5420) with the MJPEG and focus-lock settings already wired in.

What about an acer a640 4k instead

The Acer A640 4K is a solid pick for your Raspberry Pi 4 photo booth—and its Sony 1/2.8-inch sensor actually gives it a slight edge in low-light color and noise control over generic budget sensors. Like the EMEET C60E 4K, it runs driverless over USB on Linux and outputs crisp 4K stills that crop cleanly for 4x6 prints.



Acer A640 4K Webcam for PC with Sony Sensor PDAF Autofocus AI Noise Canceling Mic 2K 1080P/60fps USB A to C Adapter Computer Camera for
$56.44
eBay - rey_store5
& more

How the Acer A640 Compares for Your Booth

Acer A640 4K Webcam for PC with Sony Sensor PDAF Autofocus AI Noise Canceling Mic 2K 1080P/60fps USB A to C Adapter Computer Camera for
$56.44
eBay - rey_store5
& more
Opens in a new window


13% off
EMEET SmartCam C60E 4K / Standalone
$33.99
originally $39.15$39.15
Walmart - EMEET-Direct
& more
4.8
(2k+)
Opens in a new window

Image Sensor
Sony 1/2.8-inch CMOS
Image Sensor
1/2.8-inch CMOS
Max Resolution & FPS
4K at 30fps / 1080p at 60fps
Max Resolution & FPS
4K at 30fps / 1080p at 60fps
Field of View
77.4 degrees (slightly wider)
Field of View
73 degrees
Focus System
PDAF autofocus
Focus System
PDAF autofocus
Linux Compatibility
Plug-and-play UVC (no drivers)
Linux Compatibility
Plug-and-play UVC (no drivers)
Key Takeaways for Your Party Setup
Slightly Wider Framing: Its 77.4° field of view fits groups slightly closer to the booth than the C60E's 73° lens, which helps in a living room or party space.

Smooth Preview + High-Res Snap: It supports 1080p at 60fps over MJPEG for a fluid live preview and 4K at 30fps for full-detail captures.

Highlight & Focus Control: Reviewers note the Sony sensor handles dim rooms well, though bright spotlights can blow out highlights. Just like with the EMEET, lock the PDAF focus and manual exposure in OpenCV once you set your booth's distance and fill light so shots don't wash out or hunt mid-countdown.

Connection Tip: Use the included USB-A cable straight into the Pi 4's USB 3.0 port rather than the USB-C adapter, since one reviewer noted occasional disconnects over USB-C.

Choose the Acer A640 4K if you want the Sony sensor's cleaner low-light color and slightly wider group framing; stick with the EMEET C60E 4K if you want a slightly lower price with identical 4K and PDAF specs.

Would you like me to check current prices and shipping times for the Acer A640 4K?

Yes
Would the acer work well with a neewer basics 5" clip on righ light

The Neewer BASICS BR60 5" Ring Light works nicely with the Acer A640 4K for close-range booth shots, though you'll want to mount them side-by-side rather than clipping the light onto the camera itself.



Neewer BASICS BR60 Bi-Color LED Ring Light with Clip and Mini Tripod 5" Ring Lights, Base Models, USB Powered, 1, Weight Under lb, Not Water Resistant
$19.99
B&H Photo-Video-Audio
& more
1.0 star rating1.0

(1)

Why They Pair Well (and Two Limits to Watch)
True-to-Life Skin Tones: The Neewer BR60 has a CRI 97+ rating across 3000K–6000K color modes. That keeps the Acer's Sony sensor from pushing greenish or muddy skin tones on your glossy 4x6 prints.

Best Distance (2–4 Feet): At 10W (450 lux at 0.5m / ~1.6 ft), this 5-inch ring is built for desktop distance. It'll cleanly light 2–3 guests standing about 3 feet from the booth, though light falls off quickly past 5 feet if you try to squeeze in a large group.

Side-by-Side Mounting: Don't clip the ring light directly over the Acer's lens—the 5-inch opening can edge into the Acer's 77.4° wide-angle view, and the camera sits too deep to sit flush inside the ring. Instead, clip the Acer A640 4K to the center of your 15.6" screen and clip the Neewer BR60 right next to it (the clip fits bezels up to 1 inch thick).

Power Off the Wall, Not the Pi: Because the BR60 draws 5V/2A (10W) over USB, plug its 6-foot cable into a spare USB wall brick or powered hub rather than the Raspberry Pi 4's USB ports so the Pi doesn't hit an under-voltage warning.

Use the Neewer BASICS BR60 5" Ring Light if your guests will stand within 3–4 feet of the screen; step up to a larger 10"–12" ring light on a floor stand if you want to light bigger 5–8 person groups further back.

Would you like me to check current prices for the Neewer BASICS BR60 5" Ring Light?

Yes
I have a pair of luxceo portable photograpghy wands. 742271685172

That UPC (742271685172) is the LUXCEO Q508A, and having a pair of those blows a 5" clip-on ring light out of the water for a photo booth. Use them—you don't need to buy the Neewer light at all.



LUXCEO portable led photography light wand, LUXCEO handheld led video light 1000 lumens cri 95+ usb rechargeable with remote control
$45.00
eBay - easy-photovideo
& more
4.9 stars rating4.9

(28)

Why Your LUXCEO Pair Is Much Better for a Booth
Soft, Even Group Lighting: Each wand is 21.65 inches long and puts out 1,000 lumens at CRI 95+, so flanking the booth on the left and right gives you classic studio two-point lighting. That eliminates harsh nose shadows and lights big 5–8 person groups evenly without falling off like a 5-inch ring light.

Built-In Tripod Threads: Both wands have a standard 1/4"-20 screw thread on the bottom handle, so you can mount them straight onto light stands, small tripods, or clamp mounts on either side of your screen.

Continuous USB Power: At 100% brightness, the internal 2600mAh battery runs for about 2 hours—shorter than a full New Year's Eve party. Because the LUXCEO Q508A supports pass-through charging, keep both plugged into USB wall chargers so they stay at full output all night.

Color & Mood Control: Set both to 5500K–5700K daylight white (or slightly warmer 4000K–4500K to match indoor living room lamps) for flattering skin tones, or kick one wand into gold/blue RGB mode behind the guests as a New Year's Eve accent rim light.

Quick Setup Tip
Aim both wands slightly inward at roughly 45 degrees from each side of the Acer A640 4K rather than pointing straight at eye level—you'll get clean catchlights in everyone's eyes without blinding your guests before the shutter fires.