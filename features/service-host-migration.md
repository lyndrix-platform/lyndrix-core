# Service-Umzug zwischen Hosts (Host-Migration im IaC Orchestrator)

Stand: 2026-12-11, Idee/Design (Phase 0). Autor: Hermes im Auftrag von Marvin.
Status: 📐 Design – Entscheidungen Marvin vom 2026-12-11 eingearbeitet (Abschnitt 8), Rest offen.

## 1. Ziel

Wird ein Service im SSoT (iac-controller / `service.yml`) von Host A auf Host B verschoben,
soll der IaC Orchestrator das **erkennen** und den Umzug **vollständig begleiten**:

1. **Erkennen:** Service mit stabiler Identität (`service_id`) taucht mit neuem Ziel-Host auf,
   alter Host verliert ihn → Ereignis „Host-Migration“ statt „neuer Service + entfernter Service“.
2. **Daten migrieren:** Persistente Daten liegen **per Pflicht immer unter `/export/docker/aac-*`**
   und werden per rsync (SSH-Keys) vom alten auf den neuen Host kopiert, bevor der Service dort startet.
3. **Deployen:** Service auf Host B deployen, Health prüfen.
4. **Aufräumen mit Bestätigung:** Nach erfolgreichem Deployment erscheint in der UI unter
   **Wartung** ein Prompt „Alte Daten auf Host A löschen?“. Erst nach Bestätigung werden Container,
   Volumes und Dateien auf Host A entfernt.

## 2. Leitprinzipien

1. **Nichts geht verloren:** Alte Daten bleiben unangetastet, bis der Operator explizit bestätigt.
   Kein automatisches Löschen, auch nicht nach Timeout.
2. **Idempotent & wiederaufnehmbar:** Jeder Schritt (Stop → Sync → Deploy → Verify → Cleanup)
   hat einen persistierten Zustand; Abbruch/Neustart des Orchestrators setzt an der richtigen Stelle fort.
3. **Rollback-fähig:** Schlägt Deploy/Verify auf B fehl, kann der Service auf A wieder gestartet
   werden (Daten dort unverändert).
4. **Core bleibt dünn:** Erkennung, Migrations-Jobs und Wartungs-Prompt gehören in den
   IaC Orchestrator (Plugin). Datentransfer über einen **Connector** (Docker-/Host-Connector bzw.
   späterer `lyndrix-agent`), nicht über Core-Code.
5. **SSoT bleibt Wahrheit:** Der Umzug wird ausschließlich durch eine Änderung im SSoT ausgelöst,
   nicht durch Klicks in Lyndrix.
6. **Wartungsfenster respektieren:** Migration läuft wie jedes Deployment im nächsten Fenster
   (siehe `maintenance-windows.md`), Override „jetzt ausführen“ möglich.

## 3. Ablauf (Docker, Zielbild)

```
SSoT-Änderung (service X: host A → B)
  → Orchestrator: Plan-Diff erkennt gleiche service_id, anderer Host  ⇒ MigrationJob(X, A→B)
  → [Wartungsfenster / Override]
  1. Precheck   : A und B erreichbar, Platz auf B (du -s vs. df), Zielpfad leer/kollisionsfrei
  2. Pre-Sync   : rsync A→B im laufenden Betrieb (verkürzt Downtime)
  3. Stop A     : docker compose stop auf A (nicht down -v!)
  4. Final-Sync : rsync --delete A→B (Konsistenz), Checksummen/Größenvergleich
  5. Deploy B   : regulärer Deploy-Pfad auf B
  6. Verify     : Healthcheck/Monitoring grün für N Minuten
  7. Pending    : Status "awaiting_cleanup" → Prompt in UI unter Wartung
  8. Cleanup A  : nach Bestätigung: compose down, Volumes/Dateien auf A löschen, Audit-Eintrag
  Fehler in 5/6 → Status "failed" + Aktion "Rollback auf A" (Start auf A, B-Kopie behalten)
```

Datenbanken im Service (MariaDB/Postgres im Container): Stop vor Final-Sync reicht für
Dateikopie; optional Hook `pre_migrate`/`post_migrate` in `service.yml` für Dump/Restore.

## 4. Erkennung / Identität

**Entscheidung:** Das Backend kennt die Service-ID bereits (Grundlage der Erkennung). Zusätzlich
bekommt jede `service.yml` eine **`uid`** (stabil, UUID; einmal vergeben, nie ändern) als
SSoT-seitige Identität – damit überleben auch Umbenennungen und Repo-Umzüge. Fehlt die `uid`,
fällt der Orchestrator auf die Backend-ID zurück und meldet eine Reparatur („uid fehlt“).


- Benötigt eine **stabile `service_id`** pro Service, unabhängig von Host und Stage.
  Kandidaten: (a) `service.yml` → `metadata.id` (neues Pflichtfeld, UUID oder Slug),
  (b) Repo-Name `aac-<service>` + Instanzname, (c) Kombination Service-Name + Stage.
- Orchestrator speichert pro `service_id` den zuletzt erfolgreich deployten Host
  (`last_deployed_host`). Neuer Plan mit anderem Host ⇒ Migration statt Neu-Deploy.
- Edge-Cases: Umbenennung des Services (gleiche ID, neuer Name), Scale-out (A → A+B ist **keine**
  Migration), Stage-Wechsel, Host gelöscht/nicht erreichbar (dann nur „Neu-Deploy ohne Daten“
  mit Warnung und expliziter Bestätigung).

## 5. UI (Wartung)

- Neue Liste **„Offene Migrationen“** unter Wartung: Service, A → B, Status, Größe, Dauer.
- Pro Eintrag nach Erfolg: Button **„Alte Daten löschen“** (Bestätigungsdialog mit Pfaden und
  Größe; optional PIN-Freigabe über `pin_approval`), **„Behalten“** (Erinnerung nach X Tagen),
  bei Fehler **„Rollback“**.
- Badge im Settings → Reparaturen („1 Migration wartet auf Aufräumen“).


## 5a. Check `/export/docker` auf allen IaC-Hosts (Waisen-Daten)

- Periodischer, rein lesender Scan von `/export/docker/aac-*` auf allen vom Orchestrator verwalteten
  Hosts: Verzeichnis, Größe, letzte Änderung.
- Abgleich mit dem Soll aus dem SSoT: Ordner ohne Service auf diesem Host ⇒ **„verwaiste Daten“**
  (z. B. Reste früherer Umzüge, entfernte Services). Ordner, die nicht dem Muster `aac-*` folgen ⇒ Hinweis.
- Anzeige unter Wartung / Settings → Reparaturen; Löschen nur per Bestätigung (gleiche Freigabe wie
  Cleanup, siehe 6a). Kein automatisches Löschen.

## 5b. Pre-Deploy-Check: Mountpoints & Dateisysteme

- Vor jedem Start (Deploy, Migration, Redeploy) prüft der Orchestrator auf dem Ziel-Host:
  - alle Bind-Mount-Quellen aus der Compose/`service.yml` existieren,
  - benötigte **fstab-/Netz-Mounts** (NFS/SMB, z. B. Medien-Shares) sind tatsächlich gemountet
    (`findmnt`, nicht nur Verzeichnis vorhanden – sonst schreibt der Container ins leere Mountpoint-Verzeichnis),
  - Platz/Schreibbarkeit von `/export/docker/aac-<service>`.
- **Verhalten:**
  - Fehlender **externer** Mount (fstab/NFS), den der Service braucht ⇒ Deploy **blockiert**, Reparatur-Eintrag.
  - Eigene Daten-Verzeichnisse unter `/export/docker/aac-<service>` fehlen ⇒ **kein Abbruch**:
    bei neuen Deployments normal anlegen (Erst-Deploy darf nicht scheitern); bei bestehenden Services
    nur Warnung („Daten-Verzeichnis war leer/fehlte“).

## 6. Datenmodell / API (Skizze)

- Tabelle `orch_migrations`: `id, service_id, from_host, to_host, state, bytes, started_at,
  finished_at, verified_at, cleanup_confirmed_by, cleanup_at, error`.
- States: `planned → prechecked → presynced → stopped → synced → deployed → verified →
  awaiting_cleanup → cleaned` | `failed → rolled_back`.
- API (Plugin): `GET /migrations`, `POST /migrations/{id}/cleanup`, `POST /migrations/{id}/rollback`,
  `POST /migrations/{id}/retry`. Cleanup/Rollback nur mit `iac:manage`.
- Bus-Events: `iac.migration.started|verified|awaiting_cleanup|cleaned|failed` (Monitoring:
  Wartungszustand für X während Umzug; ITSM: Change-Record optional).

## 6a. Freigabe destruktiver Aktionen

- Basis: Rolle **`iac:manage`** reicht für Cleanup, Rollback und Löschen verwaister Daten.
- Optional: **PIN-Gate** über das Plugin `pin_approval` (Scope z. B. `iac.destructive`). Ist eine PIN
  hinterlegt, verlangen diese Aktionen zusätzlich die PIN; ohne hinterlegte PIN gilt nur die Rolle.

## 7. Nicht im Scope (P1)

- Kubernetes-Workloads (PVC-Migration) – später eigener Abschnitt.
- Live-Migration ohne Downtime.
- Cross-Site-Umzüge mit großem Datenvolumen über WAN (Hetzner ↔ onprem) – erst nach Messung.

## 8. Entscheidungen (Marvin, 2026-12-11)

1. **Service-ID:** Backend-ID vorhanden; zusätzlich `uid` in `service.yml` einführen. ✅
2. **Transport:** rsync über SSH mit den vorhandenen Keys. ✅
3. **Daten-Pfade:** Pflicht-Konvention `/export/docker/aac-*`. ✅ + Waisen-Scan (5a).
4. **Zeitpunkt:** Umzüge unterliegen den Deployment-Wartungsfenster-Regeln (inkl. Override). ✅
5. **Pre-Deploy-Mount-Check** (5b): externe Mounts blockieren, eigene FS nie blockierend. ✅
6. **Freigabe:** `iac:manage`, optional PIN-Gate (6a). ✅

## 9. Noch offen

- Erinnerung, wenn alte Daten nach X Tagen nicht gelöscht wurden (Wert für X)?
- `uid`-Rollout: per Skript in alle `aac-*`-Repos (MRs) oder beim nächsten Touch je Repo?
- Rsync direkt A→B (Host-zu-Host-Key nötig) oder über den Runner als Relay?
