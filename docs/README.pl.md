<p align="center">
  <img src="https://raw.githubusercontent.com/xsub/DrivesKeeper/main/assets/driveskeeper-icon.png?v=copper-unified-2" width="224" height="224" alt="DrivesKeeper: przyjazny grafitowy strażnik ze spójnymi miedziano-bursztynowymi talerzami HDD i układami NAND">
</p>

# DrivesKeeper

Monitor pojedynczych dysków i opcjonalnych macierzy, który patrzy szerzej niż na sam SMART „PASSED”. Łączy liczniki, błędy odczytu metadanych i logi systemu. Kod jest dostępny na licencji MIT.

**Wersja alfa.** Aktualny backend: SATA/ATA oraz Linux MD. Działają standardowy backend NVMe i modelowe wskaźniki SATA SSD. Prywatne lub nieznane metryki producenta pozostają jawnymi lukami pokrycia. eBPF służy do obserwacji opóźnień istniejącego I/O, nie do przewidywania pozostałych godzin życia dysku.

## Instalacja i próba bez dostępu do urządzeń

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/driveskeeper --version
.venv/bin/driveskeeper replay \
  --input tests/fixtures/native-sample.json \
  --directory /tmp/driveskeeper-demo
```

Syntetyczny przykład celowo zwraca **2 / CRITICAL mimo PASSED**. Nie odpytuje dysków, nie łączy się z serwerem i nie uruchamia BPF. Publiczne testy zawierają wymyślone identyfikatory, bez produkcyjnych raportów.

Program wypisuje raport na konsolę i zapisuje `latest.txt` oraz atomową kopertę `latest.json` (raport + stan). Kody: 0 OK, 1 WARN, 2 CRITICAL, 3 UNKNOWN. Stan nie rośnie bez ograniczenia; brak telemetrii nie jest traktowany jako zdrowy baseline. Zachowane incydenty wymagają przeglądu, nie znikają tylko dlatego, że przesunięto kursor logu.

## Docelowe odczyty na Linuxie

Przed użyciem należy sprawdzić inwentarz w `examples/config.json`. Ustaw `arrays: []`, jeśli nie ma RAID. Domyślna konfiguracja nie wykrywa automatycznie całego sprzętu: wskazuje tylko `/dev/sda` i `/`.

```sh
sudo /opt/driveskeeper/venv/bin/driveskeeper once \
  --config /etc/driveskeeper.json \
  --directory /var/lib/driveskeeper
```

Potrzebne są smartctl z JSON, journalctl, sysfs i mdadm dla MD. Przykłady systemd/crona są nieaktywne. Nie ma wysyłania maili, automatycznych napraw ani instalowania pakietów. Dostarczenie alarmów i niezależny nadzór braku cykli trzeba skonfigurować oddzielnie.

## Opcjonalne eBPF

`driveskeeper capabilities` sprawdza metadane dostępności bez ładowania sond. `driveskeeper ebpf-sample` to osobno uruchamiany wrapper gotowego BCC biolatency. Zwykły cykl go nie wywołuje. Narzut i zgodność z konkretnym jądrem trzeba przetestować przed użyciem. Adapter daje histogram opóźnień, nie pełne liczniki błędów/timeoutów ani zużycia NAND.

## Testy i ograniczenia

```sh
python3 -m unittest discover -s tests -v
```

Testy lokalne/offline nie wymagają roota, dysków, macierzy ani sieci. Monitor nie gwarantuje wykrycia każdej awarii i nie zastępuje kopii zapasowych. Nie rozstrzyga pewnie, czy winny jest dysk, kabel, port czy zasilanie. Progi są heurystykami i wymagają dostosowania do modelu oraz obciążenia.

Szczegóły: [główna instrukcja](../README.md), [projekt](design.md), [eBPF](ebpf.md), [eksploatacja](operations.md), [rozwój](../ROADMAP.md).

## Harmonogramy i rozwój

`driveskeeper watch --policy examples/monitor-policy.json` obserwuje wybrane dyski z osobnymi interwałami. Przy świeżym przyroście błędów skraca odstęp obserwacji metadanych, z limitem minimalnym i stopniowym uspokojeniem po stabilnych obserwacjach. Timeouty zawsze mają pierwszeństwo i wydłużają przerwę — uszkodzony dysk nie dostaje coraz cięższych zapytań.

Można włączyć SMTP (TLS/STARTTLS), domyślnie wyłączone. Replay nigdy nie wysyła maili. Opcjonalne mapowanie bloków/LVM czyta metadane; nie jest kompletną diagnostyką thin-pool/cache. OpenBSD, NetBSD, FreeBSD i HW RAID mają jawne stuby. GUI/API uprzywilejowane pozostają wyłącznie TODO w `GUI/Docker_SPA/`, bez uruchamiania dashboardu, kontenera czy socketu. [Szczegóły harmonogramów](scheduling.md).

## NVMe, SATA SSD i firmware WD

NVMe: wszystkie bity Critical Warning, spare, zużycie, błędy nośnika, transfery i shutdowny. Wiele namespace’ów nie mnoży liczników jednego kontrolera. SATA SSD: standardowe zużycie i profile znanych modeli z poprawnymi jednostkami oraz kierunkiem wskaźników. WD 230/233 nie są zgadywane jako procent życia.

`driveskeeper firmware` dekoduje dostarczone sense/UEC dla udokumentowanych Ultrastarów. Obecność/liczba ShowStopów alarmuje niezależnie od znajomości przyczyny. Reset/pusty log nie usuwa historii; CCB9/CCB10 mają jawnie niepełne mapowanie, do uzupełnienia po otrzymaniu specyfikacji i danych. To nie jest automatyczne pozyskiwanie prywatnych logów firmware.
