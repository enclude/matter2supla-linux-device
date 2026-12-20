// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later

#include "linux_yaml_config.h"

#include <iostream>
#include <string>

extern "C" void supla_vlog(int, const char*) {}

int main(int argc, char** argv) {
  if (argc != 3 && argc != 4) {
    std::cerr << "Użycie: fixture plik.yaml oczekiwany-serwer [serwer-do-zapisu]\n";
    return 2;
  }
  Supla::LinuxYamlConfig config(argv[1]);
  if (!config.init()) {
    std::cerr << "Nie można wczytać konfiguracji testowej\n";
    return 1;
  }
  char server[SUPLA_SERVER_NAME_MAXSIZE] = {};
  if (!config.getSuplaServer(server) || std::string(server) != argv[2]) {
    std::cerr << "Oczekiwano serwera '" << argv[2] << "', odczytano '" << server << "'\n";
    return 1;
  }
  // Ta sama metoda zapisu jest wywoływana po odpowiedzi natywnego autodiscover.
  if (argc == 4 && (!config.setSuplaServer(argv[3]) || !config.commitWithResult())) {
    std::cerr << "Nie można zapisać wyniku testowego autodiscover\n";
    return 1;
  }
}
