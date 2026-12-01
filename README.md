# Num Order Hub — table ordering, POS & ticket printing for restaurants

- **Customers** scan a QR code on their table and order from their phone.
- **Orders print automatically** on the kitchen and bar ticket printers and appear on the staff screens.
- **Reception has a POS screen** to take orders, apply discounts and take payment. The bill (discount, service charge, VAT, rounding and change) is calculated automatically, and a receipt prints.

**Works with no internet and no monthly cost.** Everything runs on one laptop at reception, over the restaurant's own Wi-Fi router.

Built by **Num Kunwar** · https://num.com.np

---

## What you need

- **A laptop at reception** (Windows, Mac or Linux) that stays on while you are open
- **A Wi-Fi router.** It does *not* need an internet plan.
- **Optional:** thermal ticket printers (kitchen, bar, reception), plus tablets or phones for the kitchen and bar screens

## Set up (once, about 20 minutes)

1. **Install Python (free)**, Windows only: go to https://www.python.org/downloads/, install it, and **tick "Add python.exe to PATH"**.
2. **Unzip this folder** somewhere safe, for example `Documents\NumOrderHub`.
3. **Connect the laptop to the restaurant Wi-Fi.** On Windows, set the network to **Private**.
4. **Double-click `START (Windows).bat`** (on a Mac: `START (Mac).command`).
   - **Keep the black window open.**
   - If Windows asks *"Allow access?"*, tick **Private networks** and click **Allow**.
5. The **first-time setup guide** opens. Follow it, create your own staff PIN, and **write down the recovery code** it shows.
6. **Settings → Restaurant / Bill & tax:**
   - Set your name, currency, address, phone and PAN/VAT number.
   - Set **Service charge %** and **VAT %**. The defaults are 10% and 13%; set either to 0 if you don't charge it.
   - Tick **Menu prices already include VAT** if your prices include it.
7. **Menu:** add your dishes and drinks, with photos, prices, and *Kitchen* or *Bar*.
8. **Printers:** see the next section.
9. **Router:** give the laptop a **reserved / static IP** (DHCP reservation), so the QR codes keep working.
10. **QR:** enter the number of tables and your Wi-Fi details, then click **Print table cards**.

## Ticket printers (kitchen, bar, reception)

Go to **Settings → Ticket printers**. For each printer, choose how it is connected:

| Printer type | What to choose | What to type |
|---|---|---|
| **Network / LAN / Wi-Fi printer** (most kitchen printers, e.g. Epson TM-T82, Xprinter with LAN) | *Network printer (IP address)* | The printer's IP, e.g. `192.168.1.50`. Port 9100 is used automatically. |
| **USB printer plugged into the reception laptop (Windows)** | *USB printer on Windows (shared name)* | The share name, e.g. `ReceiptPrinter` (see below) |
| **USB printer on a Mac or Linux laptop** | *USB printer on Mac/Linux* | The printer name, or leave empty for the default printer |
| **USB printer plugged into a kitchen PC or tablet** | *Print from a staff screen* | On that device: **Settings → This device prints for → Kitchen** |
| **Bar has no separate printer** | Bar: *Same printer as the kitchen* | — |

- **Find a network printer's IP address:** switch the printer off, hold the **FEED** button, and switch it on. It prints a self-test page showing the IP.
- **Share a USB printer on Windows:** install the printer's driver, then go to **Control Panel → Devices and Printers → right-click the printer → Printer properties → Sharing**. Tick **Share this printer** and give it a short name with no spaces, such as `ReceiptPrinter`.
- **Test:** press **🧪 Test print** for each printer. The status line shows ✅ or the error.
- **Automatic printing:** tick **Print kitchen & bar tickets automatically** in Settings. Every new order, from a customer's QR code or from the POS, then prints separately at the kitchen (food) and the bar (drinks).
- **Missed ticket?** Use **🖨️ Reprint** on any order card.

**Printing from a staff screen without the print pop-up:** create a Chrome shortcut on that device, with the target set to
`"C:\Program Files\Google\Chrome\Application\chrome.exe" --kiosk-printing http://LAPTOP-IP:8000/staff`.
Tickets then print silently to that device's default printer.

## Daily use

| Who | What they do |
|---|---|
| **Customer** | Scans the table QR → orders → sees live status → pays at the counter |
| **Kitchen / Bar** | A ticket prints automatically; the screen shows *Start preparing → Ready → Served* |
| **Reception: POS** | **🧾 POS** tab → choose a table or *Takeaway* → tap items → **Send to kitchen** (pay later) or **Pay now** |
| **Reception: Bills** | **💵 Bills** tab → pick the table (all its orders are combined) → add a discount if needed → **Print bill** or **Take payment** |
| **Manager** | **📊 Today:** sales, bills, discounts, service charge, VAT, payment methods, best sellers, CSV export |

### How the bill is calculated (automatically)

`Subtotal → − Discount (% or amount) → + Service charge % → + VAT % → Rounding → TOTAL`

For example: 1,460 − 10% = 1,314 → + 10% service = 1,445.40 → + 13% VAT = 1,633.30 → **1,633**.

When paying in cash, type the amount received (or tap a quick button) and the **change** is shown. Payment methods are Cash, Card, QR (Fonepay/eSewa/Khalti) and Other. If a payment was entered by mistake, **Void** the bill and the table goes back to unpaid.

## Forgot the PIN?

On the login screen, click **Forgot PIN?** and choose one of:
1. **I have my recovery code:** type the 12-letter code (like `ABCD-EFGH-JKLM`) and a new PIN.
2. **Show a reset code on the reception laptop:** a 6-digit code appears in the **black START window** on the reception laptop. Type it, plus a new PIN. The code works for 10 minutes and only once.

After a reset you get a **new** recovery code, and the old one stops working. You can also make a new recovery code any time in **Settings → Security**.

For safety, PINs are stored scrambled, never as plain text. After 5 wrong tries, logins pause for 1 minute.

## Good to know

- **No internet needed.** Customers only use the restaurant Wi-Fi.
- Some Android phones say *"Wi-Fi has no internet"*. Customers should tap **Stay connected** (this is printed on the cards).
- **Ticket printers print English letters.** Dish names in Nepali script appear as `?` on most thermal printers, so use English names (they can be Nepali words written in English, like "Sel Roti").
- **Your data** is saved in the `data` folder. Use **Settings → Download backup** every week.
- **Change the port** by running `python server.py 8080`.

## Built with

Python standard library only (no installs) · ESC/POS thermal printing · HTML, CSS and plain JavaScript · QR codes by `qrcode-generator` (MIT, Kazuhiko Arase).

## Licence

MIT — free to use and change. See `LICENSE`.
