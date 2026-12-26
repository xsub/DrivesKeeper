# Reuse i licencje

Nie skopiowano ani nie dołączono kodu źródłowego/binarnego smartmontools, mdadm ani BCC. Programy uruchamiane są jako oddzielnie zainstalowane zależności; DrivesKeeper zawiera własne parsery ich publicznych wyjść i własną logikę korelacji. Wyjściowe dane są materiałem diagnostycznym użytkownika. Nie użyto nowego zewnętrznego modułu Pythona.

- [smartmontools](https://github.com/smartmontools/smartmontools): upstream deklaruje GNU GPL v2; reuse smartctl jako osobnego procesu, bez vendoringu dekodera ATA.
- [mdadm](https://github.com/md-raid-utilities/mdadm): GNU GPL v2; reuse eksportu i istniejącej semantyki monitora, bez uruchamiania zarządzania macierzą.
- [BCC biolatency](https://github.com/iovisor/bcc/blob/master/tools/biolatency.py): nagłówek Apache-2.0; wrapper wskazuje istniejącą instalację, nie kopiuje implementacji sond. Parser zna format słowników/histogramów, który BCC wypisuje także pod nazwą JSON.
- Linux/systemd dostarczają sysfs, journalctl i tracefs; używane interfejsy odczytu, bez kopiowania kodu tych projektów.

Przy przyszłej dystrybucji obrazów lub bundlowaniu zależności trzeba zachować właściwe licencje/notices konkretnej wersji pakietów. Ten katalog nie jest taką dystrybucją i nie deklaruje ponownego licencjonowania cudzej implementacji.
