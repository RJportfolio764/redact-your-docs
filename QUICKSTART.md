# Redact Your Docs: quick-start guide

Redact Your Docs takes personal details (names, Social Security numbers, account numbers, addresses, faces) out of a
document **on your own Mac**, so you can ask ChatGPT, Claude or Gemini about it. When the AI answers, the app puts the
real names back in. It's free, there's no account, and your files are never uploaded.

**Everything happens on your device.** Names, companies and addresses are found by a local AI model, [GLiNER2 PII](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi) (open source, by Fastino, Apache-2.0). It's downloaded once during setup (about 1.2 GB) and then runs offline on your Mac's own processor. Scans and photos are read with Apple Vision, built into macOS; faces are found with YuNet (OpenCV); numbers like SSNs and bank accounts are caught by pattern rules. After setup, nothing needs the internet, and that's the whole point of the tool.

**Total time:** a few minutes of clicking, then about 5–20 minutes of waiting, once. After that, about 1 minute per document.

**Prefer pictures?** The same guide, with a picture of every screen (including the Mac's security warning), is on the
website: [Step-by-step guide with pictures](docs/guide.html).

One step per section. Do them in order. Bold words are the exact things to click.

---

## Before you start: check your Mac (30 seconds)

Click the **Apple menu** (top-left corner of your screen) → **About This Mac**. Check:

- [ ] **Chip:** it should say *Apple M1* or newer (*M2*, *M3*, *M4*…). Most Macs from late 2020 on have one. If it says *Intel*, this app won't run on this Mac (sorry).
- [ ] **macOS:** 14 Sonoma or newer. It's the line under the big name.

Also:

- [ ] **About 4 GB of free disk space.**
- [ ] **Internet for the first-time setup.** After that, it works with Wi-Fi off.

---

## Step 1. Download (2 minutes)

1. Go to the Redact Your Docs website and click **Download for Mac**.
2. **If you end up on GitHub instead:** under **Assets**, click **RedactYourDocs-mac.zip**. Ignore "Source code" and the `.sha256` files.
3. Wait for the download to finish. It's small, because the big parts come later.

---

## Step 2. Unzip it and move it to Applications (1 minute)

1. Open your **Downloads** folder.
2. **Double-click** `RedactYourDocs-mac.zip`. A folder appears next to it.
   **If you already see a folder, skip unzipping.** Safari often unzips downloads for you.
3. Open that folder. Inside is **Redact Your Docs** (the app), a short text file called *How to open Redact Your Docs*, and *Paste this into your AI first.txt* (you only need it if you attach a file instead of copying text, see Step 9).
4. **Drag "Redact Your Docs" onto "Applications"** in the Finder sidebar.

---

## Step 3. Open it and get past the security warning (2 minutes, once)

1. Open **Applications** and **double-click Redact Your Docs**.
2. Your Mac says: *"Apple could not verify 'Redact Your Docs' is free of malware…"*

   **This is expected.** Your Mac shows this for every app that isn't distributed through Apple's paid developer
   program. Redact Your Docs is free and isn't part of it. **Nothing has run yet.**

3. Click **Done**. (On some Macs the button says **OK** or **Cancel**.) **Don't click Move to Trash.**
4. Open the **Apple menu** → **System Settings** → **Privacy & Security** (in the left column).
5. **Scroll down** to the *Security* section. You'll see a line about *Redact Your Docs*. Click **Open Anyway**.
6. A box asks again. Click **Open Anyway**, then type your Mac password or use Touch ID.

> **Don't see Open Anyway?** Double-click the app again, click **Done**, then go back to **Privacy & Security** within a minute and scroll all the way down.

You only do this once. From now on it opens with a normal double-click.

---

## Step 4. Let it set itself up (about 5–20 minutes, once)

1. **One small message** appears: Redact Your Docs is setting itself up. Click **OK**.
2. **No window and no Dock icon appear. That's normal.** It works quietly in the background.
3. **If your Mac asks, allow notifications.** They show each step (*Step 1 of 4* … *Step 4 of 4*).
4. **Don't open the app again** while it works. It downloads the local AI model and tools (about 1.5 GB) once, so it can take **up to 20 minutes**, depending on your internet. You can keep using your Mac. Go get a drink.
5. When it's ready, **your web browser opens by itself** and shows the Redact Your Docs page.

> **Good to know:** the page's address starts with `127.0.0.1`, which means *this computer*. It's not a website on the internet. The badge at the top says **Running on this Mac**.

---

## Step 5. Drop in your document (30 seconds)

![The Redact Your Docs start page with a big "Drop files here" box](docs/images/quickstart-01-drop-files.png)

1. **Drag your file** (PDF, photo, Word, Excel, PowerPoint or text) onto the **Drop files here, or click to choose** box.
   Or click the box and pick the file.
2. You can drop several files at once.
3. Leave the *Options* as they are. The defaults are good.

*(The screenshots use an invented W-2 for a made-up person, "John Q. Public". No real data.)*

---

## Step 6. See what it found (10–60 seconds)

![Results page: "9 items will be redacted", a preview of the W-2 with red highlights, and a blue "Redact everything found" button](docs/images/quickstart-02-results.png)

1. Wait a few seconds. Big or scanned files take longer.
2. The page shows **how many items it found** and highlights them in red on a small preview.
3. The pills under the preview tell you what kinds of things it found (for example *Names & orgs: 2*).

---

## Step 7. (Optional) Check the list (1 minute)

![Review page: the W-2 on the left with red boxes, and a checklist of every item found on the right](docs/images/quickstart-03-review.png)

Worth doing for anything important. Detection is good, not perfect.

1. Click **Review 9 items** (the number will match your file).
2. **Untick** anything that's fine to keep.
3. Missed something? Tick **Draw a box** and drag a box over it on the page.
4. Click **Redact & verify** when you're happy, or **← Back** to return.

---

## Step 8. Redact it (10–30 seconds)

1. Click the blue **Redact everything found** button (or **Redact & verify** on the Review page).
2. Wait for the green line: **✓ verified — none of the removed data remains in the output.** The app double-checks its own work before it lets you have the file.
   "Verified" means what it removed is really gone. It can still miss things it didn't find, so look over the file or text before you share it.
   If you see a yellow **⚠** line instead, it spotted something that might still be personal: look at what it lists (use **Review** if needed) before you share the file.

![After redacting: a green "verified" line, a "Download W-2 2025.redacted.pdf" button, a "Copy text for AI" button and the "Include instructions for the AI" checkbox, ticked](docs/images/quickstart-04-redacted-copy-for-llm.png)

3. Now pick **one** of these:
   - **Copy text for AI.** Copies the cleaned text, ready to paste into a chat. Easiest. With **Include instructions for the AI** ticked (the default), the copied text starts with a short note that tells the AI what the placeholders mean.
   - **Download *your-file*.redacted.pdf.** Saves the cleaned file in Downloads, so you can attach it in the chat.

This is what the AI will see. Your details are replaced by labels like `[PERSON_1]` and `[SSN_1]`, and **the dollar amounts stay**, so the AI can still help:

![The redacted W-2: name, SSN, EIN, employer and addresses are black boxes labelled [PERSON_1], [SSN_1], [EIN_1], [ORG_1], [ADDRESS_1]; wages and tax amounts are still readable](docs/images/quickstart-05-what-the-ai-sees.png)

---

## Step 9. Ask your AI (2 minutes)

1. Open ChatGPT, Claude, Gemini or whichever AI you use.
2. **If you're attaching the file** (or unticked *Include instructions for the AI*), **first paste the note** from *Paste this into your AI first.txt* in the download folder (same text as [PASTE-INTO-YOUR-AI.md](PASTE-INTO-YOUR-AI.md)) (copy everything below the line). It tells the AI what `[PERSON_1]` and the other labels mean and asks it to keep them as they are. You need it once per conversation. Text copied with **Copy text for AI** already starts with this note.
3. **Then paste** the text you copied in Step 8 (**Cmd+V**), or attach the `.redacted.pdf`.
4. **Ask your question**, for example: *"Explain this W-2. Does the tax withheld look normal?"*
5. When the AI answers, **copy its whole answer**.

---

## Step 10. Put the real names back (30 seconds)

![Restore page: the AI's answer with [PERSON_1] and [SSN_1] pasted in the top box, and the same answer with the real name and number in the bottom box](docs/images/quickstart-06-restore.png)

1. Back on the Redact Your Docs page, click **Restore** at the top.
2. Check the box at the top shows the right document (the newest one is picked for you).
3. **Paste the AI's answer** into *The AI's answer*.
4. Click **Restore**. The box below shows the answer with the real names and numbers back in.
5. Click **Copy restored text** if you want to keep it.

The real values that match `[PERSON_1]` and the others **stay on your Mac**. They're never in the file you share.

Done with a document for good? Click **Forget real values for this document** to delete its saved real values from this Mac. After that, answers about it can't be restored.

---

## Step 11. Quit when you're done (10 seconds)

![Top of the page after clicking Quit: "Stop Redact Your Docs? Open files on this page are discarded." with a red Quit button](docs/images/quickstart-07-quit.png)

1. Click **Quit** (top right).
2. Click the red **Quit** to confirm.
3. You'll see this. Close the tab.

![A box saying "Redact Your Docs has stopped. You can close this tab."](docs/images/quickstart-08-stopped.png)

> **Closing the tab doesn't stop it.** It keeps running quietly until you click **Quit** (or restart your Mac). That's harmless, but Quit frees up memory.

---

## Next time

**Double-click Redact Your Docs** in Applications. The page opens in your browser in a few seconds. No setup, no internet needed.

**Closed the tab by mistake?** Double-click the app again. It just opens the page.

## How to stop it

Click **Quit** at the top right of the page, then the red **Quit** to confirm. Closing the tab doesn't stop it.

---

## If something goes wrong

**I can't find "Open Anyway" in Privacy & Security.**
It only shows up for a while after you try to open the app. Double-click the app in Applications once more, click **Done**, then go back to **System Settings → Privacy & Security** within a minute and scroll all the way down.

**It says "Redact Your Docs needs a Mac with Apple silicon … This Mac has an Intel processor".**
"Apple silicon" means an M1 chip or newer. This app can't run on Intel Macs. The AI parts it uses no longer support them. Sorry.

**It says it needs about 4 GB of free disk space.**
Free some space (empty the Trash, delete old downloads), then open the app again.

**Setup stopped with an error message.**
1. Click **Show log** if you're curious, or **Try again later**.
2. Check your **internet** and your **free disk space**.
3. **Open the app again.** It picks up where it left off; finished steps aren't repeated.

**Nothing seems to happen after I click OK.**
That's normal: there's no window and no Dock icon during setup. Allow notifications if your Mac asks, don't open the app again, and wait. It can take up to 20 minutes. Your browser opens by itself when it's ready.

**Setup finished, but no page opened.** Or **I closed the tab and want it back.**
Double-click **Redact Your Docs** in Applications again. If it's already running, it just opens the page.

**The page says "Redact Your Docs has stopped".**
You (or someone) clicked Quit. Open the app again.

**It missed something, or blacked out something it shouldn't have.**
Use **Review** (Step 7): untick items, or tick **Draw a box** and draw over anything it missed. Handwriting, very blurry scans and names in less-common languages are the weakest spots. **Always glance over the result before you share it.**

**Restore left some `[PERSON_1]` labels in place.**
Make sure the right document is picked at the top of the Restore page. Restore only works with the default label style (and the "realistic fake values" style), not with masks or plain labels.

---

## How to check it's private (5 minutes)

Don't just take our word for it:

1. Finish the first-time setup (Step 4).
2. **Turn Wi-Fi off** (click the Wi-Fi icon in the menu bar → switch it off). Unplug any network cable.
3. Open Redact Your Docs, drop a document and click **Redact everything found**.
4. **It still works.** Everything happens on your Mac.
5. Turn Wi-Fi back on.

Also:
- The page lives at `127.0.0.1`, which is your own computer. It ignores requests from other computers and other websites.
- There's no account and no sign-up, so there's nothing to send your files *to*.
- The code is open source. Anyone can read it. (For tech-savvy people: the license is AGPL-3.0, and each release comes with SHA-256 checksums.)
- Working copies of your files are deleted automatically 30 minutes after you last use them, and when you click Quit. Click **Delete these files from the temp folder** to delete them right away.

Remember: what's **left** in the document (amounts, form names, the rest of the text) does go to the AI when you paste it. Make sure you're comfortable with that.

---

## Uninstall (2 minutes)

1. Click **Quit** on the page (if it's open).
2. **Drag Redact Your Docs** from Applications to the **Trash**.
3. Optional, to remove everything it downloaded and saved: in Finder, choose **Go → Go to Folder…** (Shift+Cmd+G), paste each line below, press Return, and drag the folder that opens to the Trash:
   - `~/Library/Application Support/Redact Your Docs` (its tools, settings and restore keys)
   - `~/Library/Caches/redactyourdocs` (the local AI model and a cache of the downloaded components, about 2.5 GB)
   - `~/Library/Logs/Redact Your Docs` (log files; they never contain your documents)

Deleting the first folder also deletes your restore keys, so older AI answers can't be restored after that.
