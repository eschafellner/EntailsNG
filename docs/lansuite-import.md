# Benutzerimport aus LanSuite

Der Befehl `import_lansuite_users` übernimmt Konten aus der LanSuite-Tabelle `ls_user`
(JSON-Export, z. B. aus phpMyAdmin) als normale Benutzer. Die bisherigen Passwörter
funktionieren weiter.

## Ablauf

1. Verifiziertes Backup anlegen ([Backups](backups.md)).
2. Probelauf; schreibt nichts und zeigt Konflikte, MD5-Konten und frühere LanSuite-Admins:

   ```bash
   docker compose exec -T web python manage.py import_lansuite_users - --dry-run --rename 123=NeuerName < ls_user.json
   ```

   Lokal ohne Container: `python manage.py import_lansuite_users _db_dump/ls_user-1.json --dry-run …`.
3. Denselben Befehl ohne `--dry-run` ausführen. Alle Konten entstehen in einer Transaktion;
   bei einem Fehler wird nichts geschrieben.
4. Orga-Rechte bei Bedarf im Admin vergeben (die Ausgabe listet die früheren LanSuite-Admins).
5. Exportdatei löschen. Sie enthält Adressen, Geburtsdaten und Passwort-Hashes;
   `/_db_dump/` ist deshalb in `.gitignore` eingetragen.

Ein erneuter Lauf ist unschädlich: Konten, deren Benutzername und E-Mail-Adresse schon
zum selben Konto gehören, werden übersprungen.

## Was übernommen wird

| LanSuite | Entails-NG |
|---|---|
| `username` | `username` (mit `--rename ID=NAME` ersetzbar) |
| `email` | `email` (kleingeschrieben), gilt als bestätigt |
| `firstname` / `name` | `first_name` / `last_name` |
| `birthday` | `birthday` (`0000-00-00` wird leer) |
| `lastlogin` | `last_login` (Zeitzone Europe/Vienna) |
| `password` | siehe unten |

Alle Konten werden aktive Benutzer mit Rolle `USER`, ohne Staff- oder Superuser-Rechte;
`type` (LanSuite-Admin/Superadmin) wird bewusst nicht übernommen. Clans, Adressen,
Telefonnummern und alle übrigen Spalten werden nicht übernommen. Das Registrierungsdatum
ist der Importzeitpunkt, weil LanSuite keines speichert.

Der Import bricht vollständig ab, wenn ein Benutzername ungültig ist (z. B. mit `@`),
Benutzername oder E-Mail-Adresse im Export doppelt sind, schon einem anderen Konto
gehören, die Adresse durch eine [Orga-Sperre](user-bans.md) blockiert ist oder das
Passwortformat unbekannt ist.

## Passwörter

LanSuite (`inc/Classes/PasswordHash.php`) kennt drei Formate, alle über das Klartextpasswort:

- `$argon2id$…` (PHP `password_hash`): wird als `argon2$argon2id$…` gespeichert und von
  Djangos Argon2-Hasher geprüft (`argon2-cffi`).
- `$pbkdf2-sha1$<Iterationen>$<Salt>$<Hash>`: wird als `lansuite_pbkdf2_sha1$…` gespeichert
  und von `users.hashers.LanSuitePBKDF2SHA1PasswordHasher` geprüft.
- MD5 ohne Salt: wird nicht übernommen. Das Konto erhält ein unbekanntes Zufallspasswort und
  meldet sich über „Passwort vergessen“ an. Ein unbrauchbares Passwort wäre hier falsch, weil
  dafür bewusst keine Reset-Mail entsteht. Die Ausgabe listet diese Konten, damit die Orga
  sie informieren kann.

Nach dem ersten erfolgreichen Login ersetzt Django den Hash automatisch durch das
Standardverfahren (PBKDF2-SHA256). Die Einträge in `PASSWORD_HASHERS` bleiben nötig,
solange importierte Konten sich noch nicht angemeldet haben.
