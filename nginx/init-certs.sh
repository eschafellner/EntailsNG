#!/bin/sh
set -e

DOMAIN="${DOMAIN_NAME:-localhost}"
CERT_DIR="/etc/letsencrypt/live/${DOMAIN}"
FALLBACK_DIR="/etc/nginx/fallback-certs"
# SHA-256 des früher mitgelieferten, öffentlich bekannten Dummy-Schlüssels.
OLD_SHARED_KEY_SHA256="25ba1ca752151bcaf7ab59d8638414bf7fcb07b20e75cc3ef1610630f3119dd3"

# Bestehende Installationen: den alten gemeinsamen Schlüssel durch den eigenen ersetzen.
if [ -f "$CERT_DIR/privkey.pem" ] && [ "$(sha256sum "$CERT_DIR/privkey.pem" | cut -d' ' -f1)" = "$OLD_SHARED_KEY_SHA256" ]; then
    echo "⚠️ [Nginx-Init] Veralteter gemeinsamer Dummy-Schlüssel gefunden; wird ersetzt."
    rm -f "$CERT_DIR/fullchain.pem" "$CERT_DIR/privkey.pem"
fi

# Falls für diese Domain noch kein Zertifikat existiert (z.B. bei Cloudflare Tunnel oder Erststart):
# Fallback-Zertifikat kopieren, damit Nginx beim Starten niemals mit einem Fehler abbricht.
# Der Web-Container erzeugt es einmal pro Installation (manage.py generate_tls_fallback);
# ein gemeinsamer, öffentlich bekannter Schlüssel wird nicht mehr mitgeliefert.
if [ ! -f "$CERT_DIR/fullchain.pem" ] || [ ! -f "$CERT_DIR/privkey.pem" ]; then
    echo "ℹ️ [Nginx-Init] Kein SSL-Zertifikat unter $CERT_DIR gefunden."
    if [ ! -f "$FALLBACK_DIR/fullchain.pem" ] || [ ! -f "$FALLBACK_DIR/privkey.pem" ]; then
        echo "❌ [Nginx-Init] Kein Fallback-Zertifikat unter $FALLBACK_DIR. Startet der Web-Container (TLS_FALLBACK_DIR)?"
        exit 1
    fi
    echo "ℹ️ [Nginx-Init] Richte installationseigenes Fallback-Zertifikat ein, damit Nginx sauber startet..."
    mkdir -p "$CERT_DIR"
    cp "$FALLBACK_DIR/fullchain.pem" "$CERT_DIR/fullchain.pem"
    cp "$FALLBACK_DIR/privkey.pem" "$CERT_DIR/privkey.pem"
    chmod 644 "$CERT_DIR/fullchain.pem"
    chmod 600 "$CERT_DIR/privkey.pem"
    echo "✓ [Nginx-Init] Fallback-Zertifikat erfolgreich hinterlegt."
fi
