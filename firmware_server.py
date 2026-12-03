from pathlib import Path
import hashlib
import secrets

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer
from Core.patch_check import check_patch
from Core.factory_check import read_command


LAPTOP_IP = "192.168.1.4"
SWITCH_IP = "192.168.1.253"

FTP_PORT = 2121
FTP_USER = "upgrade"

TARGET_CC = "s5731-s_v200r022c10spc500.cc"
TARGET_PAT = "S5731-S_V200R022SPH227.pat"

FIRMWARE_DIR = (
    Path(__file__).resolve().parent / "firmware"
)


def sha256_file(path):
    digest = hashlib.sha256()

    with path.open("rb") as file:
        while True:
            chunk = file.read(1024 * 1024)

            if not chunk:
                break

            digest.update(chunk)

    return digest.hexdigest()


class FirmwareHandler(FTPHandler):
    def on_connect(self):
        # Принимаем подключения только от нашего свитча.
        if self.remote_ip != SWITCH_IP:
            self.close_when_done()

    def on_file_sent(self, file):
        print(
            f"\n[+] Файл передан сервером: {Path(file).name}",
            flush=True,
        )

    def on_incomplete_file_sent(self, file):
        print(
            f"\n[!] Передача прервана: {Path(file).name}",
            flush=True,
        )


def main():
    for filename in (TARGET_CC, TARGET_PAT):
        path = FIRMWARE_DIR / filename

        if not path.is_file():
            print(f"[!] Файл не найден: {path}")
            return

        if path.stat().st_size == 0:
            print(f"[!] Файл пустой: {path}")
            return

        print(f"\nФайл: {filename}")
        print(f"Размер: {path.stat().st_size:,} байт")
        print(f"SHA256: {sha256_file(path)}")

    password = secrets.token_hex(8)

    authorizer = DummyAuthorizer()
    authorizer.add_user(
        FTP_USER,
        password,
        str(FIRMWARE_DIR),
        perm="elr",
    )

    FirmwareHandler.authorizer = authorizer
    FirmwareHandler.passive_ports = range(50000, 50010)
    FirmwareHandler.banner = "NetworkResetTool firmware server"

    try:
        server = FTPServer(
            (LAPTOP_IP, FTP_PORT),
            FirmwareHandler,
        )
    except OSError as error:
        print(f"\n[!] Не удалось запустить FTP: {error}")
        print(
            "Проверь IP Ethernet-адаптера и "
            "не занят ли порт 2121."
        )
        return

    server.max_cons = 4
    server.max_cons_per_ip = 4

    print("\n[*] FTP-сервер запущен")
    print(f"Адрес: {LAPTOP_IP}:{FTP_PORT}")
    print(f"Пользователь: {FTP_USER}")
    print(f"Временный пароль: {password}")
    print(f"Каталог: {FIRMWARE_DIR}")
    print("Остановка: Ctrl+C")
    print(
        "\nЭто передача файлов. "
        "Прошивка пока не назначается и не устанавливается."
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[*] Останавливаем FTP-сервер...")
    finally:
        server.close_all()


if __name__ == "__main__":
    main()