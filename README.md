<p align="center">
  <img src="static/images/entailsng-logo.png" alt="EntailsNG Logo" width="650">
</p>

# 🚀 EntailsNG – LAN Event Management CMS (Next Generation)

Willkommen bei **EntailsNG**, der modernen Neuauflage des LAN-Party-Managementsystems für Community-Treffen, Esports-Events und LAN-Partys mit bis zu 1.000 Gästen!

Stack: **Python 3.12+ / Django 6, PostgreSQL 16, Redis 7, Nginx, Gunicorn, WhiteNoise, Pillow**.

---

## ✨ Highlights & Module im Überblick

* 🎟️ **Event- & Ticket-Management:** Registrierungen, dynamische Ticketkategorien, Zahlungsfristen & Double-Opt-In E-Mail-Verifizierung.
* 🗺️ **Interaktiver 2D-Sitzplan:** Saalplan mit Zoom, Verschieben & Echtzeit-Reservierung für bis zu 1.000 Plätze.
* 📱 **Helfer Check-in Scanner:** Vor-Ort Einlass-Tool mit Kamera-QR-Scan, akustischem Feedback, Teilnehmersuche & optionalem Gastfoto.
* 🏆 **Turnier- & Clan-Verwaltung:** Sechs Modi (Single/Double Elimination, Gruppenphase, Liga, Schweizer System, Free For All), Match-Scoring, Team-Management & Clan-Logos.
* 📰 **News & Ankündigungen:** Newsfeed mit Rich-Text-Editor, angepinnter Meldung & zeitgesteuerter Veröffentlichung.
* 🎨 **Theme-Engine & UI-Skalierung:** Zehn Themes (z. B. *Warm Amber*, *Cyberpunk Neon*, *Slate Blue*) oder eigene Farben, Logo-Upload, Global `UIScale` und 100% Backend-übersetzbare Systemtexte.
* 💾 **Vollständige Backups:** Verschlüsselte Sicherung von Datenbank und öffentlichen/privaten Medien, Download und geprüfte Wiederherstellung unter `/admin/backups/`. Einrichtung und Betrieb: [Backup-Anleitung](docs/backups.md).

---

## ⚡ Schnellstart für lokale Entwicklung (Dev-Setup)

PostgreSQL ist in allen Umgebungen erforderlich. Die Verbindung wird über
`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` und `DB_PORT` konfiguriert. Für den
Entwicklungsserver auf dem Host `DB_HOST=127.0.0.1` verwenden; in Compose ist der
Host `db`. Lokale Startskripte brechen bei fehlender Datenbankverbindung ab.

### 🐧 Linux (Fedora / Ubuntu / Debian)

EntailsNG unterstützt sowohl **Podman** (Standard auf Fedora/RHEL) als auch **Docker** (Ubuntu/Debian):

```bash
# 1. Installation (einmalig)
./install.sh --demo    # Richtet .venv ein, startet DB & erstellt synthetische Beispieldaten ohne Standardpasswörter

# 2. Server starten
./start.sh             # Startet den Django Dev-Server & prüft automatisch PostgreSQL/Redis
```

#### 🐘 Lokale Datenbanken mit Podman / Docker steuern:
Falls du die Datenbanken manuell im Hintergrund starten oder stoppen möchtest:

```bash
# Für Fedora / Podman:
systemctl --user enable --now podman.socket   # Einmalig aktivieren
podman compose up -d db redis

# Für Ubuntu / Docker:
docker compose up -d db redis

# Dev-Server starten:
source .venv/bin/activate
python manage.py runserver
```

---

### 🪟 Windows (PowerShell)

```powershell
# 1. Virtuelle Umgebung anlegen & aktivieren
python -m venv .venv
.venv\Scripts\Activate.ps1

# 2. Abhängigkeiten installieren
pip install -r requirements.txt

# 3. Konfiguration anlegen und PostgreSQL starten
Copy-Item .env.example .env
# .env bearbeiten: Schlüssel und REDIS_PASSWORD setzen, DEBUG=True, DB_HOST=127.0.0.1, BEHIND_PROXY=False,
# REDIS_URL=redis://:<REDIS_PASSWORD>@127.0.0.1:6379/1
docker compose up -d db redis

# 4. Datenbank strukturieren & Seeds ausführen
python manage.py migrate
python manage.py seed_translations
python manage.py seed_features
python manage.py seed_email_templates

# 5. Server starten
python manage.py runserver
```

---

## 🌐 Lokale Web-Adressen

Sobald der Server läuft, erreichst du die Anwendung unter:

| Bereich | Web-Adresse (URL) | Beschreibung |
| :--- | :--- | :--- |
| **🌐 Hauptseite / Dashboard** | [http://127.0.0.1:8000/](http://127.0.0.1:8000/) | Hauptübersicht mit aktuellem Event, Ticket-Status & News. |
| **🗺️ Interaktiver Sitzplan** | [http://127.0.0.1:8000/seating/](http://127.0.0.1:8000/seating/) | 2D-Saalplan mit Zoom & Sitzplatzwahl. |
| **📱 Helfer Check-in Scanner** | [http://127.0.0.1:8000/checkin/scanner/](http://127.0.0.1:8000/checkin/scanner/) | Vor-Ort Einlass-Tool für Helfer mit QR-Scanner *(Staff-Login nötig)*. |
| **🛠️ Admin-Verwaltung** | [http://127.0.0.1:8000/admin/](http://127.0.0.1:8000/admin/) | Django-Verwaltung; eigenen Zugang mit `python manage.py createsuperuser` anlegen. |

---

## 🐳 Live-Deployment (Produktion / VM / VPS)

EntailsNG ist vollständig containerisiert und kann wahlweise über einen **Linux-VPS mit Let's Encrypt** oder über einen **Cloudflare Tunnel (Heimserver / VM)** betrieben werden.

### 1. Konfiguration (`.env`) anlegen

Kopiere `.env.example` nach `.env` und befülle alle Werte:
```bash
cp .env.example .env
nano .env
```

Wichtige Parameter:
* **`SECRET_KEY`**: Neuer kryptografisch sicherer Schlüssel (`python3 -c "import secrets; print(secrets.token_urlsafe(50))"`).
* **`USER_BAN_HMAC_KEY`**: Eigener dauerhafter zufälliger Schlüssel mit mindestens 32 Zeichen für globale Orga-Sperren. Vor der ersten Sperre setzen, getrennt sichern und bei aktiven Sperren nicht ändern. Bedienung, Rechte und Migration: [Globale Orga-Sperren](docs/user-bans.md).
* **`DEBUG`**: `False`.
* **`DOMAIN_NAME`**: Deine Domain (z. B. `lan.meinedomain.de`).
* **`ALLOWED_HOSTS`**: `lan.meinedomain.de,localhost,127.0.0.1`.
* **`CSRF_TRUSTED_ORIGINS`**: `https://lan.meinedomain.de`.
* **`PUBLIC_BASE_URL`**: `https://lan.meinedomain.de`. Basis aller Links in E-Mails, z. B. zum Zurücksetzen des Passworts.
* **`DB_PASSWORD`**: Starkes PostgreSQL-Passwort.
* **`WEB_CONCURRENCY`**: Anzahl der Gunicorn-Web-Worker (Standard: 3), unabhängig von PostgreSQL-Parallel-Workern. Mehr Worker benötigen mehr RAM und können mehr gleichzeitige Datenbankverbindungen öffnen; anhand der tatsächlichen Last einstellen. Nach einer Änderung `docker compose up -d --build --force-recreate web` ausführen. Details: [Deployment-Handbuch](INSTRUCTIONS.MD).
* **`EMAIL_HOST`**, **`EMAIL_PORT`**, **`EMAIL_HOST_USER`**, **`EMAIL_HOST_PASSWORD`**: SMTP-Zugangsdaten.

---

### 2. Variante A: Deployment über Cloudflare Tunnel (Empfohlen für VM / Heimserver)

1. Im [Cloudflare Zero Trust Dashboard](https://one.dash.cloudflare.com/) einen Tunnel erstellen.
2. In der `.env` den `CLOUDFLARE_TUNNEL_TOKEN` eintragen.
3. Public Hostname im Cloudflare Dashboard auf `HTTP` -> `nginx:8080` setzen.
4. Container starten:
   ```bash
   docker compose --profile tunnel up -d --build
   # (oder: podman compose --profile tunnel up -d --build)
   ```

**Update einer bestehenden Tunnel-Installation:** Falls der Tunnel-Service bisher auf `nginx:80` zeigt, stelle ihn einmalig im Cloudflare Dashboard auf **Typ `HTTP`**, **URL `nginx:8080`** um. Der öffentliche Port 80 leitet auf HTTPS um; das alte Tunnel-Ziel kann daher eine Weiterleitungsschleife verursachen (`ERR_TOO_MANY_REDIRECTS`). Port 8080 bleibt containerintern.

```bash
git pull
docker compose --profile tunnel up -d --build
docker compose restart nginx
```

Der Nginx-Neustart liest aktualisierte Konfigurationsvorlagen ein. Das Löschen von Cookies behebt ein falsch konfiguriertes Tunnel-Ziel nicht. Weitere Deployment-Varianten und Diagnosebefehle: [Updates einspielen](INSTRUCTIONS.MD#-schritt-9-updates-einspielen).

---

### 3. Variante B: Deployment auf Linux-VPS mit Let's Encrypt

1. DNS A-Record der Domain auf die öffentliche IPv4 des VPS setzen.
2. SSL-Bootstrap-Skript ausführen:
   ```bash
   bash nginx/init-letsencrypt.sh
   ```

---

### 4. Erste Schritte nach dem Start (Superuser & Checks)

```bash
# Eigenen Superuser erstellen
docker compose exec web python manage.py createsuperuser

# System- & Sicherheitscheck ausführen (sollte 0 Fehler liefern)
docker compose exec web python manage.py check --deploy

# E-Mail-Konfiguration & Zustellbarkeit prüfen
docker compose exec web python manage.py email_doctor

# Container-Status prüfen
docker compose ps
```


---

## ✉️ E-Mail-Versand einrichten

EntailsNG versendet Registrierungsbestätigungen, Tickets und Passwort-Reset-Mails.

1. **Versandwege:**
   - **Vom Server vorgegeben (`.env`):** Nutzt die in der `.env` definierten `EMAIL_*`-Werte.
   - **Eigener SMTP-Server (Backend):** SMTP-Zugangsdaten werden direkt im Admin-Bereich unter *Allgemeine E-Mail Einstellungen* hinterlegt und verschlüsselt gespeichert.
2. **Einrichtung:**
   - Öffne im Django-Admin den Punkt **Allgemeine E-Mail Einstellungen**.
   - Wähle den gewünschten **Versandweg** und trage deine **Absenderadresse** ein (die Absenderdomain muss bei deinem Mailanbieter verifiziert sein!).
   - Klicke auf **Verbindung testen**, um die Erreichbarkeit zu prüfen.
   - Aktiviere anschließend den Schalter **Gäste erhalten E-Mails**.
3. **Diagnose-Befehl:**
   ```bash
   docker compose exec web python manage.py email_doctor
   # Optional mit echtem Testversand:
   docker compose exec web python manage.py email_doctor --send-to orga@meinedomain.de
   ```
4. **Sicherheitshinweis:**
   - `FIELD_ENCRYPTION_KEY` in der `.env` einmalig generieren und beibehalten, damit in der Datenbank gespeicherte Passwörter dauerhaft entschlüsselbar bleiben.

---

## 🛑 Container stoppen

```bash
docker compose down
# (oder: podman compose down)
```

Entwicklereinstieg: [DEVELOPER_HANDOVER.md](DEVELOPER_HANDOVER.md). Updates und Laufzeitprüfung: [docs/updating.md](docs/updating.md). Demodaten werden ausschließlich über `seed_demo_data` eingerichtet. Umzug von LanSuite: [docs/lansuite-import.md](docs/lansuite-import.md).
