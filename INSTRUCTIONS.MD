# 📖 Schritt-für-Schritt Deployment-Handbuch für EntailsNG

Willkommen beim offiziellen Deployment-Leitfaden für **EntailsNG**!  
Dieses Handbuch führt dich **von Grund auf** durch die Bereitstellung (Deployment) von **EntailsNG** auf einem Linux-Server (z. B. Ubuntu Server auf einem VPS, einem alten Laptop oder einer virtuellen Maschine).

---

## 🧭 Inhaltsverzeichnis
1. [Die Architektur: Wie EntailsNG funktioniert](#-1-die-architektur-wie-entailsng-funktioniert)
2. [Die 3 Bereitstellungswege im Vergleich](#-2-die-3-bereitstellungswege-im-vergleich)
3. [Schritt 1: Server vorbereiten (Einmalig)](#-schritt-1-server-vorbereiten-einmalig)
4. [Schritt 2: Projekt auf den Server holen](#-schritt-2-projekt-auf-den-server-holen)
5. [Schritt 3: Konfigurationsdatei (.env) befüllen](#-schritt-3-konfigurationsdatei-env-befüllen)
6. [Schritt 4A: Bereitstellung über Cloudflare Tunnel (⭐ Empfohlen für Einsteiger & Heimserver)](#-schritt-4a-bereitstellung-über-cloudflare-tunnel-weg-a)
7. [Schritt 4B: Bereitstellung auf Linux-VPS mit Let's Encrypt (Weg B)](#-schritt-4b-bereitstellung-auf-linux-vps-mit-lets-encrypt-weg-b)
8. [Schritt 4C: Lokale Entwicklung & Offline-Nutzung (Weg C)](#-schritt-4c-lokale-entwicklung--offline-nutzung-weg-c)
9. [Schritt 5: Ersteinrichtung im Admin-Dashboard (Checkliste)](#-schritt-5-ersteinrichtung-im-admin-dashboard-checkliste)
10. [Schritt 6: E-Mail-Versand (SMTP & Warteschlange) einrichten & testen](#-schritt-6-e-mail-versand-smtp--warteschlange-einrichten--testen)
11. [Schritt 7: Vor-Ort Einlass & Helfer Check-in Scanner](#-schritt-7-vor-ort-einlass--helfer-check-in-scanner)
12. [Schritt 8: Datensicherung (Backup) & Wiederherstellung](#-schritt-8-datensicherung-backup--wiederherstellung)
13. [Schritt 9: Updates einspielen](#-schritt-9-updates-einspielen)
14. [Schritt 10: Troubleshooting – Häufige Fehler & Sofortlösungen](#-schritt-10-troubleshooting--häufige-fehler--sofortlösungen)
15. [Spickzettel: Die wichtigsten Befehle & CLI-Tools](#-spickzettel-die-wichtigsten-befehle--cli-tools)

---

## 🧱 1. Die Architektur: Wie EntailsNG funktioniert

EntailsNG nutzt **Docker**. Das bedeutet: Du musst keine Datenbanken, Webserver oder Python-Pakete manuell auf deinem Server installieren – alles läuft isoliert in standardisierten Containern:

```mermaid
graph TD
    User["Besucher (Browser)"] -->|HTTPS| Cloudflare["Cloudflare Tunnel / Let's Encrypt"]
    Cloudflare -->|"HTTP intern 8080 (Tunnel) bzw. 80/443 (VPS)"| Nginx["Nginx Webserver"]
    Nginx -->|Static / Media| StaticFiles["Statische Dateien & Bilder"]
    Nginx -->|App Requests| Django["EntailsNG (Gunicorn / Django)"]
    Django --> Postgres["PostgreSQL Datenbank (Daten & User)"]
    Django --> Redis["Redis (gemeinsamer Cache)"]
```

* **`web` (Django/Gunicorn):** Das Herzstück der Anwendung.
* **`db` (PostgreSQL):** Sichere Speicherung aller Benutzer, Events, Sitzplätze und Turniere.
* **`redis` (Redis Cache):** Gemeinsamer Arbeitsspeicher-Cache der Webprozesse, z. B. für Konfiguration und Zähler. Anmeldungen, Platzreservierungen und Sitzungen liegen in PostgreSQL.
* **`nginx` (Webserver):** Liefert Bilder und CSS aus und leitet Anfragen sicher an Django weiter.
* **`email_worker`, `clan_seat_worker`, `guest_photo_worker`:** Hintergrunddienste für Mailversand, ablaufende Clan-Vormerkungen und das Löschen alter Gastfotos.
* **`certbot` / `cloudflared`:** Automatische Verschlüsselung (HTTPS / SSL) bzw. Tunnel zu Cloudflare.

---

## ⚖️ 2. Die 3 Bereitstellungswege im Vergleich

| Kriterium | 🟢 Weg A: Cloudflare Tunnel | 🔵 Weg B: Regulärer Linux-VPS | 🟡 Weg C: Lokaler PC / Laptop |
| :--- | :--- | :--- | :--- |
| **Geeignet für** | Heimserver, Mini-PC (z. B. N100/Intel NUC), lokale VM, Laptop | Gemieteter Cloud-Server (Hetzner, Netcup, Strato, DigitalOcean) | Testen & Vorbereitung auf dem eigenen Computer |
| **Portfreigaben im Router** | ❌ **Keine** (Funktioniert hinter Fritz!Box, DS-Lite, CGNAT) | ✔️ Port 80 und 443 müssen offen sein | ❌ Keine |
| **Öffentliche IP nötig?** | ❌ Nein | ✔️ Feste öffentliche IPv4 nötig | ❌ Nein |
| **HTTPS / SSL** | Automatisch via Cloudflare Edge | Automatisch via Let's Encrypt Script | HTTP (Lokal `localhost:8000`) |
| **Sicherheit** | Server-IP bleibt 100% anonym (DDoS-Schutz) | Server-IP ist öffentlich im DNS | Nur lokal erreichbar |

---

## 🛠️ Schritt 1: Server vorbereiten (Einmalig)

Logge dich per SSH auf deinem Linux-Server ein (z. B. Ubuntu Server 24.04 / 26.04 LTS):

### 1.1 System aktualisieren & Basis-Tools installieren:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl ufw docker.io docker-compose-v2
```
> *Unter Debian gibt es das Paket `docker-compose-v2` nicht in allen Versionen. Installiere Docker dort am einfachsten über das offizielle Docker-Repository (Anleitung: docs.docker.com → „Install Docker Engine on Debian“), das Docker Compose v2 als `docker-compose-plugin` mitbringt. Test: `docker compose version`.*

### 1.2 Docker-Berechtigungen für deinen Benutzer setzen:
Damit du Docker ohne `sudo` steuern kannst:
```bash
sudo usermod -aG docker $USER
newgrp docker
```
> *(Test: Führe `docker ps` aus. Es sollte eine leere Tabelle ohne Fehlermeldung erscheinen).*

---

## 📥 Schritt 2: Projekt auf den Server holen

Klone das Repository auf deinen Server. `/opt` gehört root, daher das Zielverzeichnis zuerst anlegen und deinem Benutzer übergeben:

```bash
# Zielverzeichnis anlegen und deinem Benutzer übergeben:
sudo mkdir -p /opt/entailsng
sudo chown "$USER": /opt/entailsng

# In das Zielverzeichnis klonen:
git clone https://github.com/DEIN_BENUTZERNAME/DEIN_REPO.git /opt/entailsng

# In das Verzeichnis wechseln:
cd /opt/entailsng
```

> [!NOTE]
> **Privates Repository:** Der Server braucht einen eigenen Lesezugang zu GitHub. Empfohlen ist ein **Deploy-Key**: auf dem Server `ssh-keygen -t ed25519 -f ~/.ssh/entailsng_deploy -N ""` ausführen, den Inhalt von `~/.ssh/entailsng_deploy.pub` im GitHub-Repository unter *Settings → Deploy keys* (nur Lesezugriff) hinterlegen und per SSH klonen:
> `GIT_SSH_COMMAND="ssh -i ~/.ssh/entailsng_deploy" git clone git@github.com:DEIN_BENUTZERNAME/DEIN_REPO.git /opt/entailsng`
> Damit auch spätere `git pull` den Schlüssel nutzen: `git config core.sshCommand "ssh -i ~/.ssh/entailsng_deploy"` im Projektverzeichnis.

---

## ⚙️ Schritt 3: Konfigurationsdatei (`.env`) befüllen

Kopiere die Vorlage `.env.example` in eine neue `.env`-Datei:

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

> [!IMPORTANT]
> Die fertige `.env` enthält alle Schlüssel und Passwörter. Bewahre eine Kopie **außerhalb des Servers** auf (z. B. im Passwortmanager). Ohne `FIELD_ENCRYPTION_KEY`, `BACKUP_ENCRYPTION_KEY` und `USER_BAN_HMAC_KEY` sind gespeicherte Zugangsdaten, Backups und Sperrlisten nach einem Serververlust nicht mehr nutzbar.

### 📋 Alle Einstellungen im Detail erklärt:

#### 1. Sicherheit & Domain
* **`SECRET_KEY`**: Ein langer, kryptografisch sicherer Zufallsschlüssel für Sessions und CSRF-Tokens.  
  👉 **Befehl zum Generieren:**
  ```bash
  python3 -c "import secrets; print(secrets.token_urlsafe(50))"
  ```
* **`FIELD_ENCRYPTION_KEY`**: Ein zweiter, separater Schlüssel zur Verschlüsselung (Fernet: AES-128 mit HMAC) sensibler Daten in der Datenbank (z. B. das SMTP-Passwort aus den Allgemeinen E-Mail Einstellungen).  
  👉 **Befehl zum Generieren:**
  ```bash
  python3 -c "import secrets; print(secrets.token_urlsafe(50))"
  ```
  > [!IMPORTANT]
  > Setze den `FIELD_ENCRYPTION_KEY` **einmalig vor dem ersten Start** und ändere ihn danach nicht mehr. Er ist unabhängig vom `SECRET_KEY`, sodass der `SECRET_KEY` bei Bedarf gefahrlos rotiert werden kann.

* **`USER_BAN_HMAC_KEY`**: Dritter, eigener Schlüssel (mindestens 32 Zeichen) für die E-Mail-Fingerabdrücke der Orga-Sperrliste. Vor der ersten Benutzersperre setzen und danach nicht mehr ändern. Generieren wie oben.
* **`DEBUG`**: Im Produktivbetrieb **immer `False`**! Schützt interne Fehlermeldungen und aktiviert strikte Security-Header (HSTS, Secure Cookies).
* **`DOMAIN_NAME`**: Deine Domain oder Subdomain (z. B. `lan.meinedomain.de`).
* **`ALLOWED_HOSTS`**: Erlaubte Hostnamen, durch Komma getrennt (z. B. `lan.meinedomain.de,127.0.0.1`). `127.0.0.1` ist **Pflicht**, sonst schlägt der interne Healthcheck des Web-Containers fehl.
* **`CSRF_TRUSTED_ORIGINS`**: Deine Domain mit `https://` (z. B. `https://lan.meinedomain.de`).
* **`PUBLIC_BASE_URL`**: Öffentliche Adresse mit `https://` (z. B. `https://lan.meinedomain.de`). Daraus werden die Links in Passwort-Reset- und Clan-Mails gebaut; ohne diesen Wert zeigen sie auf `http://localhost:8000`.
* **`SECURE_HSTS_PRELOAD`**: Nur auf `True` lassen, wenn du die Hauptdomain wirklich in die HSTS-Preload-Liste eintragen willst; für Test- oder Vorschau-Subdomains `False` setzen.
* **`BEHIND_PROXY`**: Im Docker- und Reverse-Proxy-Betrieb (Nginx / Cloudflare) auf `True` belassen (`HTTP_X_FORWARDED_PROTO: https`).

#### 2. Datenbank (PostgreSQL) & Redis
* **`DB_NAME`**: `entailsng_db` (Name der Datenbank)
* **`DB_USER`**: `entailsng_user` (Benutzername)
* **`DB_PASSWORD`**: Ein starkes, frei erfundenes Passwort (z. B. `MeinGeheimesDBPasswort2026!`).
* **`DB_HOST`**: `db` (im Docker-Netzwerk) bzw. `127.0.0.1` (bei direktem Host-Betrieb)
* **`DB_PORT`**: `5432`
* **`REDIS_PASSWORD`**: Pflicht für Compose; langes Zufallspasswort aus URL-sicheren Zeichen, z. B. `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. Compose startet ohne diesen Wert nicht.
* **`REDIS_URL`**: `redis://:<REDIS_PASSWORD>@redis:6379/1` (gemeinsamer Cache aller Web-Worker; Compose setzt den Wert für seine Dienste selbst aus `REDIS_PASSWORD`)

#### 3. Web-Worker (Gunicorn)
* **`WEB_CONCURRENCY`**: Anzahl der Web-Worker im Docker-Service `web`, standardmäßig `3`. Trage zum Beispiel `WEB_CONCURRENCY=2` in `.env` ein, wenn du die Zahl ändern möchtest. Das ist **keine** Einstellung für PostgreSQL-Parallel-Worker oder den separaten `email_worker`.
* Mehr Web-Worker erlauben mehr gleichzeitige Anfragen, benötigen aber mehr Arbeitsspeicher und können mehr Datenbankverbindungen und Wartezeiten an der Event-Sperre verursachen. Erhöhe die Zahl daher nur, wenn Messwerte und verfügbare Ressourcen dafür sprechen. Im lokalen Betrieb mit `./start.sh` hat die Variable keine Wirkung.
* Nach jeder Änderung den Web-Container **neu erstellen**; ein bloßes `docker compose restart web` übernimmt geänderte Umgebungsvariablen nicht:
  ```bash
  docker compose up -d --build --force-recreate web
  ```
* Diese Einstellung steht bewusst nicht im CMS-Admin: Der Admin kann laufende Gunicorn-Prozesse nicht selbst dauerhaft neu konfigurieren. PostgreSQLs `max_worker_processes` ist ein eigener Serverparameter, für den ein Datenbank-Neustart nötig ist; er behebt keine Warteschlange an der Event-Zeilensperre.

#### 4. E-Mail-Versand (SMTP)
* **`EMAIL_BACKEND`**: Auf `emails.backends.ConfiguredSMTPBackend` belassen. Nur dieses Backend berücksichtigt Absender, Sandbox-Modus und Versandweg aus dem Admin-Bereich.
* **`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`**: Zugangsdaten deines Mailanbieters. Beispiel Resend: `smtp.resend.com`, Port `587`, TLS `True`, Benutzer `resend`, Passwort = API-Key.
* Diese Werte werden **nur** verwendet, wenn im Admin unter *Allgemeine E-Mail Einstellungen* der Versandweg **„Vom Server vorgegeben (.env)“** gewählt ist (siehe [Schritt 6](#-schritt-6-e-mail-versand-smtp--warteschlange-einrichten--testen)). Alternativ lassen sich die Zugangsdaten dort direkt als „Eigener SMTP-Server“ eintragen; dann bleiben die `EMAIL_*`-Werte leer.
* **`EMAIL_ASYNC_QUEUE`**: Standardmäßig `True`. E-Mails (Tickets, Verifizierungen) werden non-blocking in einer DB-Warteschlange abgelegt und blockieren den Web-Request des Nutzers nicht.

#### 5. Speichern in `nano`:
* Drücke `Strg` + `O`, dann `Enter` (Speichern).
* Drücke `Strg` + `X` (Beenden).

---

## 🟢 Schritt 4A: Bereitstellung über Cloudflare Tunnel (Weg A)

*(Die einfachste und sicherste Methode für Heimserver, Mini-PCs, DSL-Anschlüsse und lokale VMs).*

### 1. Tunnel im Cloudflare Dashboard anlegen:
1. Öffne das [Cloudflare Zero Trust Dashboard](https://one.dash.cloudflare.com/) → **Networks** → **Tunnels**.
2. Klicke auf **Create a tunnel** → Wähle **Cloudflared** → Name vergeben (z. B. `entailsng`) → **Save tunnel**.
3. Kopiere auf der Seite „Install connector“ nur den langen Token (beginnt mit `eyJhIj...`) aus dem angezeigten Befehl – egal welches Betriebssystem ausgewählt ist. Installieren musst du nichts, das übernimmt der Container `cloudflared`. Den Token nicht in Chats oder Tickets weitergeben; bei Verdacht im Dashboard über **Refresh token** erneuern.
4. Öffne deine `.env` auf dem Server (`nano .env`) und trage den Token ein:
   ```env
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   ```
5. Klicke im Cloudflare Dashboard auf **Next** und richte den **Public Hostname** ein:
   * **Subdomain:** z. B. `lan` (oder leer lassen für die Hauptdomain)
   * **Domain:** Wähle deine Domain aus
   * **Type:** `HTTP`
   * **URL:** `nginx:8080`
6. Klicke auf **Save hostname**.

> [!NOTE]
> Laufen auf demselben Server bereits andere Projekte mit eigenem Tunnel, lege für EntailsNG einen **eigenen Tunnel** an. Ein fremder `cloudflared`-Container liegt in einem anderen Docker-Netz und erreicht `nginx:8080` nicht.

> [!TIP]
> **Tipp für Heimserver mit Pi-hole oder bestehendem Webserver:**
> Falls Port 80 oder 443 auf deinem Heimserver bereits belegt ist, kannst du in deiner `.env` einfach Ausweichports angeben (z. B. `HTTP_PORT=8080` und `HTTPS_PORT=8443`). Der Cloudflare Tunnel verbindet sich containerintern über Port 8080 mit Nginx; dieser Port wird nicht am Host veröffentlicht.

### 2. Container mit Tunnel starten:
```bash
docker compose --profile tunnel up -d --build
```

### 3. Prüfen:
```bash
docker compose --profile tunnel ps
docker compose exec -T web python manage.py check_runtime --health-host 127.0.0.1 --require-redis
docker compose logs cloudflared | grep "Registered tunnel connection"
```
Alle Dienste außer `nginx`, `cloudflared` und `backup_worker` sollten `healthy` melden (diese drei haben keinen Healthcheck). Danach die Seite von außen über `https://lan.meinedomain.de` aufrufen – ein grüner interner Check bestätigt die Cloudflare-Einstellung nicht.

Nginx nimmt Tunnel-Anfragen über den internen Port 8080 entgegen. Mit diesem Tunnel-Ziel und dem integrierten Fallback-Zertifikat ist deine LAN-Party-Webseite unter `https://lan.meinedomain.de` erreichbar.

---

## 🔵 Schritt 4B: Bereitstellung auf Linux-VPS mit Let's Encrypt (Weg B)

### 1. DNS A-Record setzen:
Erstelle bei deinem Domainanbieter einen **A-Record**, der auf die öffentliche IP-Adresse deines Servers zeigt:
* `lan.meinedomain.de` $\rightarrow$ `123.45.67.89`

### 2. Firewall konfigurieren:
```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

### 3. SSL-Zertifikat automatisch ausstellen & Stack starten:
```bash
bash nginx/init-letsencrypt.sh
```
Das Skript erstellt die Zertifikate automatisch, bindet sie ein und startet alle Container inklusive automatischer Zertifikatserneuerung.

---

## 🟡 Schritt 4C: Lokale Entwicklung & Offline-Nutzung (Weg C)

Für lokales Testen oder Vor-Ort-Betrieb in einer Halle ohne Internetverbindung:

* **100% Offline-fähig:** EntailsNG benötigt im Betrieb keinen Internetzugang. Alle Schriften (*Barlow Condensed*, *DM Sans* und *JetBrains Mono*) sind als WOFF2 direkt unter `/static/fonts/` lokal im Projekt abgelegt (keine Abrufe von Google Fonts). Auch QR-Codes und Tickets werden rein server- bzw. clientseitig erzeugt.
* **PostgreSQL erforderlich:** Auch Entwicklung und Offline-Betrieb verwenden PostgreSQL. `start.sh` und `install.sh` prüfen die konfigurierte Datenbankverbindung und versuchen bei Bedarf, PostgreSQL und Redis via Podman/Docker zu starten. Ist PostgreSQL nicht erreichbar, brechen sie mit einer Fehlermeldung ab. Bei einer nativen Installation PostgreSQL vorher starten und `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` und `DB_PORT` in `.env` setzen; für lokale Container `DB_HOST=127.0.0.1` verwenden.

```bash
# 1. Setup ausführen (einmalig; optional mit Flag '--demo' für Test-Events, Sitzplan & Accounts)
./install.sh --demo

# 2. Server starten (prüft automatisch Pakete & Datenbank)
./start.sh
```
Rufe im Browser auf: `http://127.0.0.1:8000/`  
*(Der Helfer Check-in Scanner steht unter `http://127.0.0.1:8000/checkin/scanner/` bereit).*

---

## 👤 Schritt 5: Ersteinrichtung im Admin-Dashboard (Checkliste)

Sobald die Container laufen, führe folgende Schritte durch:

### 1. Administrator-Konto erstellen:
Frische Installationen starten aus Sicherheitsgründen standardmäßig mit einer sauberen, leeren Datenbank ohne Testbenutzer. Lege daher dein persönliches Administrator-Konto an:
```bash
docker compose exec web python manage.py createsuperuser
```
Gib deinen gewünschten Benutzernamen, E-Mail-Adresse und ein Passwort ein.

> [!NOTE]
> Für synthetische Beispieldaten auf einer frischen Demo-Datenbank: `docker compose exec -e DEMO_MODE=True web python manage.py seed_demo_data`. Der Generator erstellt keine Standardadminzugänge und keine nutzbaren Gastpasswörter. Einen Administrator mit `createsuperuser` anlegen; für einen Gastlogin bei Bedarf individuell `changepassword demo_guest_1` verwenden. Vorhandene Fachdaten werden nicht zurückgesetzt. Der historische JSON-Snapshot ist kein unterstützter Importweg.

### 2. Im Admin-Bereich einloggen:
Öffne `https://deine-domain.de/admin/` und melde dich an.

### 3. Checkliste für die Event-Vorbereitung:
- [ ] **Hauptveranstaltung anlegen (`Veranstaltungen`):**
  - Titel, Beschreibung, Veranstaltungsort, Start- und Endzeitpunkt sowie max. Teilnehmerzahl eintragen und im Status **Entwurf** speichern.
  - Das Häkchen **Aktive Hauptveranstaltung** noch nicht setzen: Ein Entwurf lässt sich nicht als aktiv speichern. Das erledigt der letzte Punkt dieser Checkliste.
- [ ] **Ticketkategorien anlegen (`Ticket-Kategorien`):**
  - z. B. *Standard Ticket (30,00 €)*, *Clan-Ticket*, *VIP / Sponsor*. Der Preis gehört zur Kategorie, nicht zur Veranstaltung. Die Kategorien lassen sich auch direkt im Formular der Veranstaltung eintragen.
  - Ohne eigene Kategorie legt das System beim Speichern eine kostenlose Kategorie *Standard* an. Preis vor dem Anmeldestart prüfen.
- [ ] **Sitzplan erstellen (`Sitzpläne / Hallen`):**
  - Klicke auf **Editor öffnen**, wähle Spalten und Zeilen (z. B. 20x15) und zeichne Tische, Gänge, Bühne und Catering-Bereiche ein.
- [ ] **Zahlungsdaten hinterlegen (`Allgemeine Konfiguration`):**
  - **Kontoinhaber** & **IBAN** (sowie optional BIC) eintragen.
  - EntailsNG erzeugt für jeden Gast auf dem Dashboard automatisch den genormten **EPC-QR-Code (GiroCode)** nach EPC069-12-Standard. Banking-Apps (Sparkasse, VR-Banken, DKB, ING, N26 etc.) übernehmen Betrag, IBAN und den 8-stelligen Buchungscode fehlerfrei per Kamerascan.
- [ ] **Design & Branding (`Individualisierung & Branding`):**
  - Eigenes Logo und Favicon hochladen, eines der zehn Farbschemata wählen (Standard: *Warm Amber*; außerdem *Cyberpunk Neon*, *Slate Blue*, *Emerald Gaming*, *Quake 99*, *HnX*, *Arena Pro*, *Cyberdeck*, *Mainframe*, *Daylight Projector*) oder *Benutzerdefiniert* mit eigenen Farben.
  - UI-Skalierung wählen (*Sehr klein*, *Klein*, *Mittel (Standard)*, *Groß*, *Sehr groß*) sowie optional eigenes CSS hinterlegen (nur Superuser; unsichere Ausdrücke wie JavaScript oder `@import` werden abgelehnt, Layout-Fehler nicht).
- [ ] **Rechtliches & Datenschutz (`Individualisierung & Branding` → Abschnitt „Rechtliche Hinweise“, nur Superuser):**
  - Impressum und Datenschutzerklärung hinterlegen (Rich-Text Editor). Der integrierte Cookie-Hinweis informiert Besucher transparent über technisch notwendige Session-Cookies.
- [ ] **Nur für Demo-Umgebungen: Demo-Daten einrichten (`Individualisierung & Branding`):**
  - Bei ausdrücklich aktivem DEMO_MODE können Superuser eine frische Umgebung mit synthetischen Beispieldaten einrichten. Vorhandene Fachdaten werden nicht gelöscht; vollständige Wiederholungen ändern die Demo nicht. Einen destruktiven Reset bietet diese Aktion nicht.
- [ ] **E-Mail-Versand einrichten:** [Schritt 6](#-schritt-6-e-mail-versand-smtp--warteschlange-einrichten--testen). Ohne betriebsbereiten Versand lässt sich die Anmeldung nicht öffnen.
- [ ] **Zum Schluss die Anmeldung öffnen (`Veranstaltungen`):**
  - Die Veranstaltung in der Liste markieren und die Aktion **Bereitschaft prüfen und Anmeldung öffnen** ausführen. Sie prüft Zeitraum, Ort, Kapazität, Tickets, E-Mail-Versand und Zahlungsdaten, öffnet die Anmeldung und macht die Veranstaltung zur aktiven Hauptveranstaltung (es kann immer nur eine geben).

---

## ✉️ Schritt 6: E-Mail-Versand (SMTP & Warteschlange) einrichten & testen

EntailsNG versendet E-Mail-Verifizierungscodes, Buchungsbestätigungen, Tickets und Passwort-Reset-Mails.

### 1. Empfohlene SMTP-Anbieter:
* **Resend** (sehr modern, 3.000 Mails/Monat kostenlos)
* **Brevo / Sendinblue** (300 Mails/Tag kostenlos)
* **Eigener Webhoster** (z. B. Hetzner, Strato, All-Inkl)

### 2. Im Admin-Bereich konfigurieren:
1. Öffne im Django-Admin den Menüpunkt **Allgemeine E-Mail Einstellungen**.
2. Wähle den gewünschten **Versandweg** (frische Installationen stehen auf „Noch nicht eingerichtet“ und versenden nichts):
   - **Vom Server vorgegeben (.env):** nutzt `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` usw. aus der `.env` (siehe [Schritt 3](#-schritt-3-konfigurationsdatei-env-befüllen)).
   - **Eigener SMTP-Server:** Hostname, Port (z. B. `587` mit TLS oder `465` mit SSL), Benutzername und Passwort hier eintragen (das Passwort wird verschlüsselt gespeichert).
3. Trage die **Absenderadresse** ein (sie muss zu einer beim Anbieter verifizierten Domain gehören) und optional **Absendername** und **Reply-To**.
4. Klicke auf **Verbindung testen**.
5. Prüfe, dass der Schalter **Gäste erhalten E-Mails** aktiv ist (Standard: an).

> [!NOTE]
> Nach Änderungen an den `EMAIL_*`-Werten in der `.env` Web- und Worker-Container neu erstellen: `docker compose --profile tunnel up -d` (bzw. mit deinen Profilen). Ein bloßes `restart` übernimmt geänderte Umgebungsvariablen nicht.

### 3. Asynchrone Warteschlange (E-Mail Queue):
Um Seitenladezeiten im Browser zu minimieren, werden E-Mails standardmäßig asynchron in eine Datenbank-Warteschlange eingereiht (`EMAIL_ASYNC_QUEUE=True`) und im Hintergrund versendet.
Im Docker-Compose-Setup wird dafür automatisch ein eigener Hintergrund-Worker (`email_worker`) betrieben, der die Queue kontinuierlich (`process_email_queue --daemon`) abarbeitet.
```bash
# Warteschlange manuell anstoßen / abarbeiten:
docker compose exec web python manage.py process_email_queue

# Manuell als Daemon im Hintergrund laufen lassen (z. B. ohne Docker):
python manage.py process_email_queue --daemon --interval 5
```

### 4. Diagnose-Tool ausführen:
```bash
# E-Mail-Gesundheitscheck:
docker compose exec web python manage.py email_doctor

# Mit echtem Testversand an deine Adresse:
docker compose exec web python manage.py email_doctor --send-to deine@email.de
```

---

## 📱 Schritt 7: Vor-Ort Einlass & Helfer Check-in Scanner

Für den Einlass am Empfang deiner LAN-Party bietet EntailsNG ein spezialisiertes, schnelles Einlass-Werkzeug.

### 1. Aufruf & Berechtigung:
* **URL:** `https://deine-domain.de/checkin/scanner/` (oder lokal `http://127.0.0.1:8000/checkin/scanner/`)
* **Zugriff:** Für alle Benutzerkonten mit Mitarbeiter-Status (`is_staff=True` bzw. Helfer/Orga-Rolle).
* **Teilnehmer:** Gäste finden ihren persönlichen Einlass-QR-Code und Ticket-Code direkt auf ihrem Dashboard (der Startseite `/`).

### 2. Die 3 flexiblen Einlass-Methoden:
1. **📷 Integrierter Kamera-Scan:**
   - Helfer öffnen die Scanner-Seite auf ihrem Smartphone, Tablet oder Laptop mit Webcam und klicken auf **Kamera Starten**.
   - Erkennt Ticket-QR-Codes (vom Handy-Display des Gasts oder Ausdruck) in Sekundenbruchteilen mit sofortigem visuellem & akustischem Signal (Erfolg/Warnung/Fehler).
2. **⌨️ Hardware-Handscanner (USB / Bluetooth):**
   - Unterstützt handelsübliche 2D-Barcode-Scanner (Tastatur-Emulation). Der Code wird automatisch in das manuelle Eingabefeld fokussiert und mit `[Enter]` sofort eingecheckt.
3. **🔍 Live-Teilnehmerliste & Schnellsuche:**
   - Echtzeit-Suche nach Benutzername, echtem Namen, Tischnummer (z. B. `A-12`) oder Ticket-Code.
   - Filter nach Status (*Noch nicht da*, *Eingecheckt*, *Unbezahlt*).
   - Drücken der `[Enter]`-Taste checkt automatisch den obersten Treffer der Liste ein.

### 3. Sicherheitsprüfungen beim Einlass:
* **Bezahlstatus:** Unbezahlte Tickets werden abgelehnt und rot gekennzeichnet. Zahlt der Gast vor Ort, markiert die Orga die Anmeldung im Admin unter **Anmeldungen** als bezahlt; danach klappt der Check-in. Der Scanner selbst nimmt keine Zahlungen an.
* **Schutz vor doppeltem Check-in:** Verhindert das versehentliche mehrfache Einchecken desselben Tickets.
* **Sperren und falsche Veranstaltung:** Gesperrte oder gelöschte Konten sowie Tickets anderer, beendeter oder abgesagter Veranstaltungen werden abgelehnt.
* **Gastfoto (optional):** Der [erweiterte Check-in](docs/extended-checkin.md) zeigt beim Scan das hinterlegte Foto des Gastes.
* **Keine Altersprüfung:** Der Scanner zeigt weder Geburtsdatum noch Altersfreigaben. Ausweise bei Bedarf selbst kontrollieren.

### 4. Vor dem Veranstaltungstag:
* **Limits anheben:** Vor Ort teilen sich meist alle Gäste eine IP-Adresse. Mit den Vorgaben sind dann nur 5 Registrierungen in 10 Minuten möglich, und 25 falsche Passwörter in 5 Minuten sperren den Login für alle, auch für die Orga. Für die Veranstaltung in der `.env` zum Beispiel setzen:
  ```env
  REGISTRATION_RATE_LIMIT_PER_IP=100
  LOGIN_RATE_LIMIT_PER_IP=500
  ```
  Danach die Container mit `docker compose --profile tunnel up -d` (bzw. deinen Profilen) neu erstellen; ein bloßes `restart` übernimmt die Werte nicht.
* **Abendkasse:** Gäste melden sich nur bis zum Eventstart selbst an. Danach legt die Orga Anmeldungen im Admin unter **Anmeldungen → Hinzufügen** an und weist bei Bedarf dort den Sitzplatz zu. Der Gast braucht dafür ein Benutzerkonto. Bei voller, beendeter oder abgesagter Veranstaltung ist keine Anmeldung möglich.
* **Backup:** Kurz vor der Veranstaltung eine Sicherung erstellen und herunterladen ([Schritt 8](#-schritt-8-datensicherung-backup--wiederherstellung)).

---

## 💾 Schritt 8: Datensicherung (Backup) & Wiederherstellung

1. Einen eigenen `BACKUP_ENCRYPTION_KEY` generieren, in `.env` eintragen und
   zusätzlich außerhalb des Servers aufbewahren:
   ```bash
   python3 -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
   ```
2. Den optionalen Backup-Worker starten:
   ```bash
   docker compose --profile backups up -d --build
   docker compose exec web python manage.py seed_translations
   ```
3. Als Superuser `/admin/backups/` öffnen, Beschreibung und Wartungsfenster
   bestätigen und das fertige Backup herunterladen. Die Sicherung enthält die
   Datenbank sowie öffentliche und private Medien.
4. Zur Wiederherstellung eine Sicherung auswählen oder hochladen, die Vorprüfung
   abwarten und den vollständigen Datenersatz mit dem aktuellen
   Administratorpasswort bestätigen. Das System erstellt vorher eine zusätzliche
   Sicherung und setzt bei Fehlern auf den vorherigen Zustand zurück.

Die Anwendung ist während der Datenaufnahme und während des Datenwechsels im
Wartungsmodus; die Dauer hängt von Datenmenge und Infrastruktur ab. Nach einer
Wiederherstellung neu anmelden und den E-Mail-Versand erst nach Prüfung der
Outbox freigeben. Softwarestand, Migrationsstand und Datenbank-Hauptversion müssen
zur Sicherung passen.

`.env`, Schlüssel, Quellcode und Zertifikate separat sichern. Die vollständige
[Backup-Anleitung](docs/backups.md) beschreibt Schlüsselverwaltung, Speicherbedarf,
CLI, Wiederherstellung auf einem neuen Server und Wiederaufnahme nach einem
Prozessabbruch.

---

## 🔄 Schritt 9: Updates einspielen

Wenn es neue Versionen oder Verbesserungen von EntailsNG gibt:

> [!IMPORTANT]
> **Vor** dem Update ein Backup erstellen und den bisherigen Git-Commit notieren, **direkt nach** dem Update ein neues. Eine Sicherung lässt sich nur mit dem Softwarestand wiederherstellen, mit dem sie erstellt wurde.

```bash
cd /opt/entailsng

# Neuesten Code abrufen:
git pull
```

Wähle danach die Befehle für deine Deployment-Variante. Migrationen laufen beim Start des Web-Containers automatisch.

> [!IMPORTANT]
> Gib bei jedem Update **alle** Profile an, die du nutzt (z. B. `--profile tunnel --profile backups`). Nur die Dienste der angegebenen Profile werden neu gebaut – ein vergessener Backup-Worker liefe sonst mit altem Code weiter.

### Weg A: Cloudflare Tunnel

**Bei bestehenden Installationen mit dem bisherigen Tunnel-Ziel `nginx:80` ist eine einmalige Umstellung erforderlich:** Öffne im Cloudflare Dashboard den öffentlichen Hostnamen deines Tunnels und stelle den Service auf **Typ `HTTP`**, **URL `nginx:8080`**. Port 8080 ist containerintern und muss nicht am Server freigegeben werden.

```bash
docker compose --profile tunnel up -d --build
# Nginx liest die aktualisierten Konfigurationsvorlagen beim Neuerstellen ein:
docker compose --profile tunnel up -d --force-recreate nginx cloudflared
# Prüfen:
docker compose exec -T web python manage.py check_runtime --health-host 127.0.0.1 --require-redis
docker compose --profile tunnel ps
```

Der öffentliche Port 80 leitet auf HTTPS um. Zeigt der Tunnel weiterhin auf `nginx:80`, kann deshalb eine Weiterleitungsschleife entstehen (siehe Problem 5 unten). Das Löschen von Cookies behebt diese serverseitige Konfiguration nicht.

### Weg B: Linux-VPS mit Let's Encrypt

```bash
docker compose --profile vps up -d --build
docker compose --profile vps up -d --force-recreate nginx
# Prüfen:
docker compose exec -T web python manage.py check_runtime --health-host 127.0.0.1 --require-redis
docker compose --profile vps ps
```

Das Profil `vps` startet auch den Certbot-Dienst zur Zertifikatserneuerung.

Die bestehenden Daten-Volumes werden von diesen Update-Befehlen weiterverwendet. Details und Rückfallhinweise: [docs/updating.md](docs/updating.md).

---

## 🩺 Schritt 10: Troubleshooting – Häufige Fehler & Sofortlösungen

### ❌ Problem 1: `container entailsng_web is unhealthy`
* **Ursache:** Die Datenbank war beim Start noch nicht ganz bereit oder der Healthcheck hat keine Antwort erhalten.
* **Lösung:** Prüfe die Logs mit:
  ```bash
  docker compose logs -f web
  ```

### ❌ Problem 2: `CSRF verification failed / 403 Forbidden beim Login`
* **Ursache:** Die in `.env` eingetragene URL bei `CSRF_TRUSTED_ORIGINS` stimmt nicht exakt mit der im Browser aufgerufenen Adresse überein.
* **Lösung:** Prüfe in der `.env`:
  ```env
  CSRF_TRUSTED_ORIGINS=https://deine-echte-domain.de
  ```
  *(Achte auf `https://` und eventuelle Subdomains wie `lan.`)*.

### ❌ Problem 3: `E-Mail-Versand schlägt fehl / Port 587 Timeout`
* **Ursache:** Viele Cloud-Hoster (z. B. Hetzner, DigitalOcean) sperren Port 587 für Neukunden standardmäßig gegen Spam.
* **Lösung:** 
  1. Nutze Port `465` mit SSL (`EMAIL_PORT=465`, `EMAIL_USE_SSL=True`, `EMAIL_USE_TLS=False`).
  2. Oder nutze Resend auf Port `2587`.
  > Diese `.env`-Werte wirken nur beim Versandweg „Vom Server vorgegeben (.env)“; beim Versandweg „Eigener SMTP-Server“ Port und Verschlüsselung im Admin ändern.
  3. Prüfe die Diagnose mit `docker compose exec web python manage.py email_doctor`.

### ❌ Problem 4: `FATAL: password authentication failed for user`
* **Ursache:** Das Passwort in der `.env` wurde nachträglich geändert, aber das bestehende PostgreSQL-Volume enthält noch das alte Passwort.
* **Lösung:** Entweder in der `.env` das alte Passwort wieder eintragen, oder (falls noch keine echten Daten existieren) das Volume zurücksetzen:
  ```bash
  docker compose down -v
  docker compose up -d
  ```

### ❌ Problem 5: `Zu oft weitergeleitet / ERR_TOO_MANY_REDIRECTS` nach einem Update mit Cloudflare Tunnel

* **Ursache:** Der Tunnel verbindet sich noch mit `nginx:80`. Dieser öffentliche HTTP-Eingang leitet auf HTTPS um; Tunnel-Anfragen benötigen den internen Eingang auf Port 8080.
* **Lösung:** Stelle im Cloudflare Dashboard beim öffentlichen Hostnamen den Service auf **Typ `HTTP`**, **URL `nginx:8080`**. Führe danach auf dem Server aus:
  ```bash
  docker compose --profile tunnel up -d --build
  docker compose --profile tunnel up -d --force-recreate nginx cloudflared
  ```
  Cookie-Löschen oder Inkognito-Modus beheben die serverseitige Weiterleitungsschleife nicht. Falls die Seite danach weiterhin nicht erreichbar ist, prüfe Status und Logs:
  ```bash
  docker compose --profile tunnel ps
  docker compose --profile tunnel logs --tail=100 nginx cloudflared web
  ```

---

## 📋 Spickzettel: Die wichtigsten Befehle & CLI-Tools

| Was möchtest du tun? | Befehl mit Docker | Befehl ohne Docker (lokal) |
| :--- | :--- | :--- |
| **Status aller Container** | `docker compose --profile tunnel ps` (bzw. deine Profile) | – |
| **Live-Logs verfolgen** | `docker compose logs -f web` | Im Terminal von `./start.sh` |
| **Administrator anlegen** | `docker compose exec web python manage.py createsuperuser` | `python manage.py createsuperuser` |
| **System-Seeds einspielen** | `docker compose exec web python manage.py seed_translations` | `python manage.py seed_translations` |
| **Feature-Flags seeden** | `docker compose exec web python manage.py seed_features` | `python manage.py seed_features` |
| **Mail-Vorlagen seeden** | `docker compose exec web python manage.py seed_email_templates` | `python manage.py seed_email_templates` |
| **Mail-Queue abarbeiten** | `docker compose exec web python manage.py process_email_queue` | `python manage.py process_email_queue` |
| **Mail-Queue Worker-Logs** | `docker compose logs -f email_worker` | `python manage.py process_email_queue --daemon` |
| **Backup-Worker starten** | `docker compose --profile backups up -d --build` | `python manage.py process_backup_jobs --daemon` |
| **Backup-Worker-Logs** | `docker compose logs -f backup_worker` | Ausgabe des Backup-Workers |
| **E-Mail-Diagnose / Test** | `docker compose exec web python manage.py email_doctor` | `python manage.py email_doctor` |
| **Sicherheits-Check** | `docker compose exec web python manage.py check --deploy` | `python manage.py check --deploy` |
| **Runtime-Check** | `docker compose exec -T web python manage.py check_runtime --health-host 127.0.0.1 --require-redis` | – |
| **Server neu starten** | `docker compose --profile tunnel restart` (bzw. deine Profile) | `./start.sh` neu ausführen |
| **Server stoppen** | `docker compose --profile tunnel down` (bzw. deine Profile; **nie** `-v`, das löscht alle Daten) | `Strg + C` |
| **Update mit Cloudflare Tunnel** | `git pull && docker compose --profile tunnel up -d --build && docker compose --profile tunnel up -d --force-recreate nginx cloudflared` (Tunnel-Service: `HTTP` → `nginx:8080`) | – |
| **Update auf VPS mit Let's Encrypt** | `git pull && docker compose --profile vps up -d --build && docker compose --profile vps up -d --force-recreate nginx` | – |
| **Update lokal durchführen** | – | `git pull && ./start.sh` |
