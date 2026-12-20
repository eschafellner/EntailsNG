# Konzept: Django 6.2 LTS und MCP-Schnittstelle

Stand: 20. Dezember 2026. Status: **Wechsel auf Django 6.1 umgesetzt und geprüft, Produktivupdate offen. MCP zurückgestellt: Das Konzept steht, umgesetzt wird es erst bei späteren Nacharbeiten.** Die Anmeldung öffnet am 10. Januar 2027, die LAN findet im August 2027 statt.

## Empfehlung

1. **Django:** Noch vor dem Anmeldestart auf 6.1 wechseln und 6.2 LTS erst nach der LAN einführen. Version 6.2 erscheint laut Hersteller erst im April 2027, also mitten in der laufenden Anmeldung. 6.1 erhält bis Dezember 2027 Sicherheitsupdates und deckt die LAN vollständig ab.
2. **MCP:** Für spätere Nacharbeiten zurückgestellt, ohne festen Termin. Bei einer Umsetzung mit einem reinen Lesezugang für die Orga beginnen: als vollständig optionaler Dienst, der im Admin eingeschaltet und dort auf einzelne Bereiche beschränkt wird, mit persönlichen Zugangsschlüsseln. Schreiben folgt erst nach einer Erprobung, zuerst nur für Entwürfe.
3. **Getrennt halten:** Zwei eigene Pull Requests. Bis zum 10. Januar hat der Anmeldestart Vorrang.

Getroffene und offene Entscheidungen stehen [am Ende](#entscheidungen).

## Teil A: Django 6.2 LTS

### Ausgangslage

| Reihe | Sicherheitsupdates bis | Bedeutung |
| --- | --- | --- |
| 6.0 (bisher 6.0.11) | April 2027 | Läuft vor der LAN aus, ein Wechsel ist Pflicht |
| 6.1 (aktuell 6.1.4) | Dezember 2027 | Stand für Anmeldung und LAN |
| 6.2 LTS (April 2027) | April 2030 | Ziel nach der LAN |

Ein Versionswechsel vor der LAN ist in jedem Fall nötig, weil die Unterstützung für 6.0 im April endet. Am ruhigsten ist er jetzt, solange keine Anmeldungen und Zahlungen im System sind. Ein direkter Sprung auf 6.2 läge dagegen im Mai im laufenden Betrieb.

Quelle: [Django-Versionsübersicht](https://www.djangoproject.com/download/). Python 3.12 und PostgreSQL 16 erfüllen die Anforderungen von 6.2. PostgreSQL 16 ist dort die Mindestversion.

### Was der Probelauf ergab

Am 20. Dezember 2026 lief die vollständige Testsuite in getrennten Wegwerf-Umgebungen auf drei Ständen:

| Stand | Tests | Zusätzliche Fehler gegenüber heute |
| --- | --- | --- |
| 6.0.11 | 1.689 | – |
| 6.1.4 | 1.689 | 1: eigene Versionsprüfung |
| 6.2 Entwicklungsstand | 1.689 | 1: dieselbe Versionsprüfung |

- In allen drei Läufen schlug außerdem der Linktest der Dokumentation fehl, weil das Container-Image `docs/` nicht enthält. Mit Django hat das nichts zu tun.
- `manage.py check` meldet keine Probleme, `makemigrations --check` keine fehlenden Migrationen.
- Django selbst bringt für die genutzten Bestandteile bisher keine neuen Migrationen mit. Der Rückweg auf den alten Stand bleibt damit einfach.

Für 6.2 gilt das Ergebnis nur vorläufig, weil der Entwicklungsstand nicht die fertige Version ist. Das Aussehen der Adminseiten und der Editor im Browser waren nicht Teil des Probelaufs; für 6.1 wurden sie bei der Umsetzung von A1 geprüft.

### Arbeitspakete

**A1 – Wechsel auf 6.1 (klein bis mittel, bis 5. Januar 2027)**

Stand 20. Dezember 2026: umgesetzt und geprüft, das Produktivupdate steht aus. Alle 1.690 Tests, Paket-Audit und Container-Smoke sind fehlerfrei. 116 Adminaufrufe verhielten sich im Browser unter 6.0.11 und 6.1.4 gleich, abgesehen vom neuen Formularlayout. Update und Rückweg mit derselben Datenbank waren erfolgreich.

- Pin und Lockfile auf das neueste 6.1.x setzen. Keine weiteren Paketupdates in denselben Pull Request aufnehmen.
- [scripts/dependency_inventory.py](../scripts/dependency_inventory.py) akzeptiert fest nur Django 6.0. Reihe und Mindeststand anheben und die zugehörigen Tests anpassen. Der Schutz gegen ein versehentliches Zurückstufen bleibt erhalten.
- Adminseiten im Browser prüfen. Seit 6.1 sind die Aktionsknöpfe und die Navigationszeile im Admin anders aufgebaut. Betroffen sind sechs eigene Vorlagen: Turnier, Turnierneustart, Benutzer, Gastfotos, Sperren und E-Mail-Bereinigung.
- TinyMCE im Browser prüfen. Das Paket nennt offiziell nur Django bis 5.2, WhiteNoise bis 6.0. Beide liefen im Probelauf fehlerfrei.
- Vollständige CI, Paket-Audit und Container-Smoke. Danach Produktivupdate nach [Updates und Betrieb](updating.md) mit Backup davor und danach. Das neue Backup ist nötig, weil sich eine Sicherung nur mit dem Softwarestand wiederherstellen lässt, mit dem sie erstellt wurde.

**Stichtag:** Ist A1 am 5. Januar nicht vollständig abgenommen, öffnet die Anmeldung mit 6.0.11. Der Wechsel auf 6.1 folgt dann in einem Wartungsfenster vor April.

**A2 – 6.2 beobachten (klein, ab Februar)**

- Zusätzlicher CI-Job, der die Suite gegen die jeweils neueste 6.2-Version ausführt. Er meldet Fehler, blockiert aber keine Pull Requests.

**A3 – Wechsel auf 6.2 LTS (mittel, September bis Oktober 2027)**

- Pin und Lockfile auf das neueste 6.2.x setzen. `asgiref` muss dabei mindestens auf 3.14 steigen.
- Löschen im Admin mit eingeschränkten Orga-Rollen testen. 6.2 prüft zusätzlich die Löschrechte für abhängige Objekte.
- Prüfung und Produktivupdate wie bei A1, spätestens im November, weil die Unterstützung für 6.1 im Dezember endet.

**A4 – Mailkonfiguration modernisieren (mittel, erst nach der LAN)**

Django ersetzt die `EMAIL_*`-Einstellungen durch `MAILERS`. Die alten funktionieren in 6.2 weiter und entfallen erst mit Django 2028. Der Umbau berührt [settings.py](../config/settings.py), [emails/backends.py](../emails/backends.py), [emails/services.py](../emails/services.py) und viele Tests. Er bringt vor der LAN keinen Nutzen, gefährdet aber den Mailversand. Zwei Kleinigkeiten können mit: die Signatur von `get_actions` in [tournaments/admin.py](../tournaments/admin.py) und `cached_property` in [news/models.py](../news/models.py).

### Risiken

| Risiko | Vorkehrung |
| --- | --- |
| A1 wird bis zum Anmeldestart nicht fertig | Stichtag 5. Januar, sonst Start mit 6.0.11. |
| Neue Sicherheitslücke in 6.1 während der Anmeldung | Patch innerhalb der Reihe 6.1 einspielen. Das ist deutlich kleiner als ein Reihenwechsel. |
| Fehler erst im Betrieb sichtbar | Vorheriges Image behalten. Solange keine neue Migration dazukommt, genügt der Rücktausch, sonst das Backup. |
| Änderungen kurz vor der LAN | Ab 1. Juli 2027 nur noch Sicherheitsupdates und Fehlerkorrekturen. |

## Teil B: MCP-Schnittstelle

Status: **zurückgestellt für spätere Nacharbeiten.** Nichts davon ist umgesetzt. Den Versuchsaufbau enthält das Projekt nicht.

### Nutzen

MCP (Model Context Protocol) ist ein offener Standard, über den KI-Programme wie Claude auf andere Systeme zugreifen. Die Orga könnte EntailsNG damit in normaler Sprache befragen:

- „Wie viele Gäste haben bezahlt, und wer ist über der Zahlungsfrist?“
- „Welche Turnierspiele warten noch auf eine Bestätigung?“
- „Was steht in unserer Wissensbasis zum Netzwerkaufbau?“

### Aufbau

```text
Claude ── HTTPS ──> nginx ── /mcp ──> Dienst „mcp“ ──> vorhandene Services ──> PostgreSQL, Redis
                      └───── / ─────> Dienst „web“ (unverändert)
```

- **Eigener Container statt Erweiterung der Website.** Die Website hat nur drei gleichzeitige Arbeitsprozesse, KI-Anfragen sollen sie nicht belegen. Über ein Compose-Profil `mcp` bleibt der Dienst ausgeschaltet, bis ihn jemand bewusst startet.
- **Offizielles Python-SDK `mcp` 2.x.** Das Protokoll wurde am 28. Juli 2026 grundlegend geändert. Das SDK bedient alte und neue Programme mit demselben Server. Ein selbst geschriebener Endpunkt müsste beide Varianten dauerhaft pflegen. `django-mcp-server` scheidet aus: letzte Version vom Oktober 2025, nur für Django 4 und 5 ausgewiesen.
- **Vorhandene Services wiederverwenden.** Die Werkzeuge rufen dieselben Funktionen auf wie die Website, zum Beispiel `EventLifecycleService` und `PaymentDeadlineService`. Fachregeln werden nicht kopiert.

### Was der Versuch ergab

Ein Wegwerf-Aufbau mit dem SDK 2.4.0, dem 6.2-Entwicklungsstand und einem Werkzeug auf Basis der echten Services zeigte:

| Prüfung | Ergebnis |
| --- | --- |
| Protokollversionen 2026-07-28 und 2025-11-25 | Beide funktionieren mit demselben Server |
| Kein Schlüssel, falscher Schlüssel, Schlüssel eines Gastkontos | Abgewiesen (401) |
| Fremder Hostname | Abgewiesen (421) |
| 40 gleichzeitige Aufrufe | Alle fehlerfrei |
| Datenbankverbindungen danach | **78 von 100 belegt**. Mit Schließen nach jedem Aufruf: 0 |
| Bedarf | Rund 340 MB Arbeitsspeicher, 24 zusätzliche Pakete |

Die Datenbankverbindungen sind der wichtigste Befund: Ohne Gegenmaßnahme könnte der Dienst die Website lahmlegen. Das Schließen nach jedem Aufruf und eine Obergrenze für gleichzeitige Aufrufe sind deshalb Pflicht und werden getestet.

### Ein- und Ausschalten

MCP ist vollständig optional. Solange niemand die folgenden Schritte ausführt, verhält sich EntailsNG wie heute.

1. **Einmalig auf dem Server:** Den Dienst über das Compose-Profil `mcp` starten. Aus dem Admin heraus geht das bewusst nicht, weil die Website dafür Zugriff auf Docker bräuchte.
2. **Im Admin:** Hauptschalter „MCP-Schnittstelle aktiv“, standardmäßig aus. Er wirkt ab der nächsten Anfrage. Ist er aus, weist der Dienst alle Anfragen ab. Der Container belegt weiter Arbeitsspeicher, bis er gestoppt wird.
3. **Anzeige:** Der Admin zeigt, ob der Dienst läuft. Läuft er nicht, startet die Website trotzdem normal (B3).

### Freigaben im Admin

Auf welche Bereiche MCP zugreifen darf, wird im Admin festgelegt:

| Bereich | Werkzeuge | Auswahl |
| --- | --- | --- |
| Veranstaltungsstatus | `event_status` | Aus / Lesen |
| Anmeldungen und Zahlungsstand | `registration_summary` | Aus / Lesen |
| Check-in | `checkin_summary` | Aus / Lesen |
| Sitzplan | `seating_overview` | Aus / Lesen |
| Turniere | `tournament_status`, `tournament_standings` | Aus / Lesen |
| Wissensbasis | `knowledge_search`, `knowledge_page` | Aus / Lesen, ab Stufe 2 zusätzlich Entwürfe |
| News | erst ab Stufe 2 | Aus / Entwürfe |

Dazu kommt die Einstellung **„Benutzernamen ausgeben“**: Aus bedeutet nur Zahlen, An zusätzlich Benutzernamen. Standard ist Aus.

- **Start:** Bei der Einführung stehen alle Bereiche auf „Aus“.
- **Unsichtbar statt nur gesperrt:** Gesperrte Bereiche erscheinen nicht in der Werkzeugliste. Ein Aufruf trotzdem, etwa aus einer zwischengespeicherten Liste, wird abgewiesen.
- **Drei Prüfungen:** Ein Zugriff gelingt nur, wenn der Bereich im Admin freigegeben ist, der persönliche Schlüssel ihn enthält und die Person das passende Django-Recht hat. Ein Schlüssel kann nur freigegebene Bereiche enthalten. Wird ein Bereich später gesperrt, gilt das sofort auch für vorhandene Schlüssel.
- **Sofort wirksam:** Der Dienst liest Hauptschalter und Freigaben bei jeder Anfrage neu und speichert sie nicht zwischen.
- **Wer ändern darf:** Nur Superuser. Jede Änderung erscheint im Änderungsverlauf des Admins.
- **Nicht freischaltbar:** Was unter [Datenschutz und Sicherheit](#datenschutz-und-sicherheit) als „nie ausgegeben“ und unter Stufe 3 als „dauerhaft ausgeschlossen“ steht, ist fest im Code gesperrt und erscheint im Admin nicht als Option. Ein falscher Klick kann keine sensiblen Daten freigeben.

### Zugang und Rechte

- **Persönliche Schlüssel.** Orga-Mitglieder erstellen sie nach erneuter Passworteingabe. Ein Schlüssel wird einmal angezeigt, nur als Hash gespeichert, läuft nach 90 Tagen ab und lässt sich jederzeit sperren.
- **Prüfung bei jedem Aufruf.** Das Konto muss aktiv, nicht gesperrt und Orga-Mitglied sein und das passende Django-Recht besitzen. Zusätzlich muss der Bereich im Admin freigegeben und im Schlüssel enthalten sein. Auch Superuser bekommen nur, was Freigabe und Schlüssel erlauben.
- **Notausschalter.** Der Hauptschalter im Admin sperrt alle Zugriffe ab der nächsten Anfrage, alternativ wird der Container gestoppt.
- **Protokoll.** Person, Schlüssel, Werkzeug, Zeitpunkt und Ergebnis, aber keine Inhalte. Aufbewahrung 90 Tage.
- **Anfragelimit** je Schlüssel über das vorhandene `reserve_rate_limit`.

Claude kann einen solchen Schlüssel als festen Anfrage-Header mitsenden, sowohl in Claude Code als auch bei eigenen Konnektoren in den Claude-Apps ([Herstellerangaben](https://claude.com/docs/connectors/building/authentication)). Zwei Grenzen:

- Die Claude-Apps greifen aus dem Internet zu. EntailsNG muss dafür öffentlich per HTTPS erreichbar sein, bei Cloudflare gegebenenfalls mit einer Ausnahme für `/mcp`. Claude Code verbindet sich vom eigenen Rechner und funktioniert auch im lokalen Netz.
- In Team- und Enterprise-Konten teilen sich alle Mitglieder einen Schlüssel. Für die vorgesehenen persönlichen Konten spielt das keine Rolle.

### Andere KI-Programme und Agenten

MCP ist nicht an Claude gebunden. Jedes Programm, das MCP über HTTP spricht und einen Schlüssel mitsenden kann, lässt sich anschließen:

| Programm | Mit persönlichem Schlüssel nutzbar |
| --- | --- |
| Claude-Apps, Claude Code | Ja |
| Codex, Gemini CLI, Cursor | Ja |
| n8n und eigene Agenten | Ja |
| ChatGPT im Browser | Nein, verlangt OAuth (Stufe 3) |

Grundlage sind Hersteller- und Anbieterdokumentationen. Geprüft wurde bisher nur das offizielle SDK als Gegenstelle.

- **Automatische Agenten** ohne Menschen im Gespräch bekommen einen eigenen Schlüssel mit möglichst wenigen Bereichen und bleiben auf Lesen beschränkt.
- **Agenten untereinander** verbindet MCP nicht. Sie können EntailsNG aber gemeinsam nutzen: Ab Stufe 2 legt ein Agent einen Entwurf an, und nach der Veröffentlichung durch die Orga kann ein anderer ihn lesen. Ein direkter Austausch zwischen Agenten ist nicht vorgesehen.

### Umfang in Stufen

**Stufe 1 – Lesen (Empfehlung für den Start)**

| Werkzeug | Inhalt |
| --- | --- |
| `event_status` | Status, Auslastung, Anmeldebereitschaft |
| `registration_summary` | Anmeldungen nach Status und Ticket, überfällige Zahlungen |
| `checkin_summary` | Eingecheckt, noch erwartet |
| `seating_overview` | Freie, vorgemerkte und belegte Plätze |
| `tournament_status` | Turniere, offene und unbestätigte Spiele |
| `tournament_standings` | Tabellen und Platzierungen |
| `knowledge_search`, `knowledge_page` | Veröffentlichte Seiten der Wissensbasis |

**Stufe 2 – Schreiben (nach der Erprobung)**

| Was die KI schreiben könnte | Wirkung | Empfehlung |
| --- | --- | --- |
| Wissensbasis: neue Seite oder neue Fassung einer Seite | Nur Entwurf. Die veröffentlichte Fassung bleibt, bis jemand aus der Orga veröffentlicht. | Ja |
| News: neuer Beitrag | Nur Entwurf, für Gäste unsichtbar. Bestehende Beiträge werden nicht geändert. | Ja |
| Turnierergebnis: Punkte und Sieger eines Spiels | **Sofort wirksam**, der Sieger rückt im Turnierbaum weiter. | Vorerst nein |

News sind im Datenmodell standardmäßig veröffentlicht. Das Werkzeug muss den Entwurfsstatus deshalb ausdrücklich setzen, abgesichert durch einen Test. Turnierergebnisse kämen nur mit Versionsprüfung und ausdrücklicher Bestätigung in Frage. Jeder Schreibbereich wird im Admin einzeln freigegeben, siehe [Freigaben im Admin](#freigaben-im-admin).

**Stufe 3 – Nur bei Bedarf**

- OAuth-Anmeldung für ChatGPT, Team-Konten oder Gäste. `django-oauth-toolkit` deckt die Anforderungen seit Version 3.4 ab, unterstützt aber offiziell erst Django bis 6.0. Vor einem Release für die dann eingesetzte Django-Reihe nicht beginnen.

**Dauerhaft ausgeschlossen:** Zahlungen buchen, Check-in, Sperren, Rechte, Konten löschen, Anmeldung öffnen, Veranstaltung beenden, Maileinstellungen und Backups.

### Datenschutz und Sicherheit

- **Abgefragte Daten verlassen den Server** und gehen an den KI-Anbieter der jeweiligen Person. Vor der Freischaltung die Datenschutzerklärung ergänzen und klären, ob ein Auftragsverarbeitungsvertrag nötig ist. Dieses Konzept ersetzt keine Rechtsberatung.
- **Standardmäßig nur Zahlen.** Benutzernamen erst, wenn sie im Admin freigegeben sind. Nie ausgegeben werden Klarnamen, E-Mail-Adressen, Geburtsdaten, Gastfotos, Ticketcodes, Sperrgründe und Zugangsdaten.
- **Eingeschleuste Anweisungen.** Gäste bestimmen Texte wie Teamnamen selbst und könnten darin Anweisungen an die KI verstecken. Deshalb beginnt der Zugang rein lesend, Kontaktnachrichten bleiben außen vor und Gasttexte werden gekürzt und als Daten gekennzeichnet.
- **Wartungsmodus.** Die Sperre der Website gilt nicht automatisch für den neuen Dienst. Er muss `access_guard()` aus [backups/locking.py](../backups/locking.py) nutzen. Nach einer Wiederherstellung werden alle Schlüssel ungültig.

### Arbeitspakete

| Paket | Inhalt | Aufwand |
| --- | --- | --- |
| B1 | App `mcp_access`: Hauptschalter und Bereichsfreigaben, Schlüssel, Protokoll, Adminseiten | Mittel |
| B2 | Dienst mit SDK, Freigabe- und Rechteprüfung, Verbindungsgrenzen, Werkzeuge der Stufe 1 | Mittel |
| B3 | Container mit eigenem Build-Ziel und Lockfile, damit die Website die 24 Pakete nicht mitträgt. nginx-Route, die auch bei gestopptem Dienst startet | Klein |
| B4 | Tests für jedes Werkzeug mit und ohne Recht und Freigabe, Datenfelder, Limits, Wartungsmodus und Last. Container-Smoke, Paket-Audit und Anleitung erweitern | Mittel |
| B5 | Erprobung mit zwei bis drei Orga-Mitgliedern, zuerst mit Demodaten | Klein |

**Abnahme von Stufe 1:** Kein Werkzeug gibt ein ausgeschlossenes Feld aus. Ein gesperrter Schlüssel wirkt beim nächsten Aufruf, ebenso ein im Admin gesperrter Bereich oder der ausgeschaltete Hauptschalter. Gesperrte Bereiche fehlen in der Werkzeugliste. Die Website bleibt bei 40 gleichzeitigen MCP-Aufrufen normal nutzbar. Bei gestopptem Dienst oder ausgeschaltetem Hauptschalter verhält sich EntailsNG wie heute.

## Zeitplan

| Zeitraum | Betrieb | Django |
| --- | --- | --- |
| Bis 5. Januar 2027 | Server, Mail, Inhalte und Rechte fertigstellen | A1: Wechsel auf 6.1 (umgesetzt, Produktivupdate offen) |
| 10. Januar | **Anmeldung öffnet** | – |
| Mitte Januar bis Februar | Anmeldung läuft | A2 einrichten |
| März | Anmeldung läuft | – |
| April bis Juni | Anmeldung läuft, Generalprobe | Nur Patches für 6.1 |
| Ab 1. Juli | Vorbereitung | Nur Sicherheitsupdates und Fehlerkorrekturen |
| August | **LAN** | – |
| September bis November | Nachbereitung | A3: 6.2 LTS, danach A4 |

**MCP** ist für spätere Nacharbeiten zurückgestellt und hat keinen Termin. Für eine Umsetzung rund sechs Wochen für B1 bis B4 und einen Monat Erprobung (B5) einplanen. Vom 1. Juli 2027 bis zur LAN kommen keine neuen Funktionen dazu. Stufe 2 und 3 folgen frühestens nach einer erfolgreichen Erprobung.

## Entscheidungen

**Getroffen am 20. Dezember 2026**

- Die Anmeldung öffnet am 10. Januar 2027.
- MCP steht nur der Orga zur Verfügung.
- Genutzt werden persönliche Konten. Persönliche Schlüssel genügen, OAuth ist nicht nötig.
- Django wechselt jetzt auf 6.1 und nach der LAN auf 6.2 LTS.
- MCP ist vollständig optional. Der Dienst wird einmalig auf dem Server gestartet und im Admin über einen Hauptschalter freigegeben. Auf welche Bereiche MCP zugreifen darf, wird ebenfalls im Admin festgelegt. Alles ist standardmäßig aus.
- Benutzernamen gibt MCP nur aus, wenn sie im Admin freigegeben sind. Klarnamen, E-Mail-Adressen und die übrigen sensiblen Daten bleiben fest gesperrt.
- MCP wird vorerst nicht umgesetzt und für spätere Nacharbeiten zurückgestellt.

**Offen**

| Frage | Empfehlung |
| --- | --- |
| Wann wird MCP umgesetzt? | Frei wählbar, aber nicht zwischen 1. Juli 2027 und der LAN. Vor der Freischaltung die Datenschutzerklärung ergänzen. |
| Was darf die KI schreiben? | Nach der Erprobung Entwürfe für Wissensbasis und News, vorerst keine Turnierergebnisse. |
