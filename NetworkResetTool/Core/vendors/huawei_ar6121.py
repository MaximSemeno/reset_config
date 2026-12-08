import re
import time
from dataclasses import dataclass

from Core.factory_check import (
    PROMPT,
    clean_terminal,
    package_name,
    parse_startup,
    read_command,
    check_ar_config,
)
from Core.first_login import HuaweiFirstLogin


LOG_DIR = "flash:/logfile/"

YES_NO = re.compile(r"\[y/n\]\s*:\s*\Z", re.IGNORECASE)

SAVE_QUESTION = (
    "Warning: All the configuration will be saved to the next "
    "startup configuration. Continue? [y/n]:"
)

REBOOT_QUESTION = "System will reboot! Continue? [y/n]:"

REBOOT_STARTED = re.compile(
    r"^\s*Info:\s*system is rebooting, please wait",
    re.IGNORECASE | re.MULTILINE,
)


def main_barcode(output, model):
    """Берём BarCode только из Board Properties главной платы."""
    main_board = False
    properties = False
    board = {}
    candidates = []

    for raw in [*output.splitlines(), "[end]"]:
        line = raw.strip()

        if line.startswith("[") and line.endswith("]"):
            if properties and board.get("boardtype", "").upper() == model:
                candidates.append(board.get("barcode", ""))

            header = line[1:-1].casefold().replace("_", " ")

            if header != "board properties":
                main_board = header == "main board"

            properties = main_board and header == "board properties"
            board = {}

        elif properties and "=" in line:
            key, value = line.split("=", 1)
            board[key.strip().casefold()] = value.strip()

    if len(candidates) != 1 or not re.fullmatch(
        r"[A-Za-z0-9_-]+", candidates[0]
    ):
        raise ValueError("Не удалось определить BarCode главной платы")

    return candidates[0]


def inventory(connection):
    """Собираем имена файлов внутри flash:/logfile/ и его подпапок."""
    files = set()
    skipped = []
    pending = [LOG_DIR]

    while pending:
        directory = pending.pop()
        output = read_command(connection, "dir " + directory)
        lines = [line.strip() for line in output.splitlines()]

        expected_header = "directory of " + directory.rstrip("/").casefold()
        has_header = any(
            line.rstrip("/").casefold() == expected_header for line in lines
        )
        has_footer = any(
            re.search(r"\btotal (?:available|size)\b|\btotal\s*\(", line, re.I)
            for line in lines
        )

        if (
            not has_header
            or not has_footer
            or re.search(r"(?im)^\s*Error:", output)
        ):
            skipped.append(directory + " (каталог не прочитан полностью)")
            continue

        for line in lines:
            if not re.match(r"^\d+\s+", line):
                continue

            if re.match(r"^[\d,]+\s+\w+\s+total\b", line, re.I):
                continue

            # Idx Attr Size Date(месяц день год) Time FileName
            parts = line.split(maxsplit=7)
            if len(parts) != 8 or not re.fullmatch(
                r"[d-][a-z-]{3}", parts[1], re.I
            ):
                skipped.append(directory + " (нераспознанная строка)")
                continue

            name = parts[-1]
            if name in (".", ".."):
                continue

            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                skipped.append(directory + name + " (имя пропущено)")
                continue

            path = directory + name
            if parts[1].startswith("d"):
                pending.append(path + "/")
            else:
                files.add(path)

    return files, skipped


@dataclass
class HuaweiAR6121:
    connection: object
    model: str
    sysname: str

    @classmethod
    def from_version(cls, connection, output):
        match = re.search(
            r"(?im)^\s*Huawei\s+(AR6121E?)\s+Router uptime is\b",
            output,
        )
        if not match:
            return None

        prompt = re.search(r"(?:^|\n)\s*<([^<>\r\n]+)>\s*\Z", output)
        if not prompt:
            raise ValueError("Не получен sysname маршрутизатора")

        return cls(connection, match[1].upper(), prompt[1])

    def _reply(self, command, timeout=90, boot=False):
        """Отправляем одну строку и ждём вопроса, приглашения или reboot."""
        self.connection.send_command(command)
        deadline = time.monotonic() + timeout
        raw = ""

        while time.monotonic() < deadline:
            chunk = self.connection.read_output(wait=0.3)
            if not chunk:
                continue

            raw += chunk
            text = clean_terminal(raw).strip()

            if boot and REBOOT_STARTED.search(text):
                return text

            if PROMPT.search(text) or YES_NO.search(text):
                return text

        raise TimeoutError("Время ожидания ответа маршрутизатора истекло")

    @staticmethod
    def _question(text, pattern):
        # Длинное предупреждение может переноситься в терминале.
        text = " ".join(text.split())
        return re.search(pattern + r"\s*\Z", text, re.I) is not None

    def _stop(self, answer, reason):
        if YES_NO.search(answer):
            self.connection.send_raw("\x03")  # Ctrl+C
        raise ValueError(reason)

    

    def wait_for_console(self, initial="", timeout=600):
        ready = re.compile(
            r"^[ \t]*(?:User interface con0 is available|"
            r"Please press ENTER|Press ENTER to get started|"
            r"Login authentication)[.!]?[ \t]*$",
            re.IGNORECASE | re.MULTILINE,
        )
        deadline = time.monotonic() + timeout
        buffer = initial

        while True:
            if ready.search(clean_terminal(buffer)):
                return True

            if time.monotonic() >= deadline:
                return False

            chunk = self.connection.read_output(wait=0.3)
            buffer = (buffer + chunk)[-8192:]

    def _reset_and_reboot(self, progress):
        reply = self._reply("factory-configuration reset")

        warning = (
            r"Warning: It will clean the configuration which you have saved\."
            r" If you have set the factory-configuration by hand, [^?]*?"
            r"when you restart the device\. Continue\? \[y/n\]:"
        )
        if not self._question(reply, warning):
            self._stop(reply, "Не получен знакомый вопрос factory-configuration reset")

        reply = self._reply("y", timeout=120)
        if not PROMPT.search(reply) or not re.search(
            r"(?im)^\s*Info: Successfully set factory config!\s*$", reply
        ):
            self._stop(reply, "Маршрутизатор не подтвердил подготовку сброса")

        progress("Сброс подготовлен, ожидается перезагрузка")
        reply = self._reply("reboot")

        # На вопрос о сохранении текущей конфигурации отвечаем n.
        if self._question(reply, re.escape(SAVE_QUESTION)):
            reply = self._reply("n")

        # Ответ y отправляем только на вопрос «System will reboot!».
        if not self._question(reply, re.escape(REBOOT_QUESTION)):
            self._stop(reply, "Не получен знакомый вопрос о перезагрузке")

        progress("Перезагрузка запрошена, ожидается подтверждение")
        reply = self._reply("y", boot=True, timeout=180)
        started = REBOOT_STARTED.search(reply)
        if not started:
            self._stop(reply, "Устройство не подтвердило начало перезагрузки")
        return reply[started.end():]
    
    def clean_logs(self):
                    files, initial_skips = inventory(self.connection)
                    refusals = []
            
                    for path in sorted(files):
                        reply = self._reply("del /unreserved " + path)
            
                        if YES_NO.search(reply):
                            expected = (
                                f"Warning: The contents of file {path} "
                                "cannot be recycled. Continue? [Y/N]:"
                            )
                            if not self._question(reply, re.escape(expected)):
                                self._stop(reply, "Неизвестный вопрос при удалении " + path)
            
                            reply = self._reply("y", timeout=180)
            
                        if not PROMPT.search(reply):
                            self._stop(reply, "Неизвестный ответ при удалении " + path)
            
                        error = re.search(r"(?im)^\s*Error:[ \t]*([^\n]+)", reply)
                        if error:
                            refusals.append(f"{path[len(LOG_DIR):]} ({error[1].strip()})")
            
                    remaining, final_skips = inventory(self.connection)
                    count = len(remaining)
            
                    if final_skips:
                        summary = f"logfile: осталось файлов — не менее {count} (обход неполный)"
                    else:
                        summary = f"logfile: осталось файлов — {count}"
            
                    print(summary)
                    
                    return summary
    
    def reset(self, progress):
        initial = self._reset_and_reboot(progress)

        login = HuaweiFirstLogin(self.connection)
        progress("Первый вход после сброса")
        login.login(initial=initial, create_user=True)

        progress("Проверяем конфигурацию. Временная учётка активна")
        read_command(self.connection, "Y",timeout=30)
        read_command(self.connection, "undo terminal monitor")
        progress("Отчистка logfile")
        try:
            logs=self.clean_logs()
            
        except (ValueError, TimeoutError, RuntimeError):
                        raise RuntimeError(
                            "Количество оставшихся файлов неизвестно"
                        ) from None
        progress("Отчистка logfile завершена", log_summary=logs)
        output = read_command(self.connection, "display current-configuration")

        

        try:
            verdict = check_ar_config(output, login.username)
        except ValueError as error:
            verdict = f"Проверка не завершена: {error}"

        def cleanup_status(message):
            progress(f"{verdict} | Повторный сброс: {message}")

        
        cleanup_status("запрошен")
        self._reset_and_reboot(cleanup_status)
        cleanup_status("перезагрузка началась")
        return

    def process(self, report):
        label = read_command(self.connection, "display elabel")
        barcode = main_barcode(label, self.model)
        number = report.add_device(self.model, self.sysname, barcode)

        stage = "Чтение параметров загрузки"
        logs = ""

        def progress(message, *, log_summary=None):
            nonlocal stage, logs
            if log_summary is not None:
                logs=log_summary
            stage = message
            text = " | ".join(filter(None, (stage, logs)))
            print(text)
            report.add_result(number, text)

        try:
            startup = parse_startup(
                read_command(self.connection, "display startup")
            )
            report.add_software(
                number,
                package_name(startup["startup system software"]),
                package_name(startup["startup patch package"]),
            )

            print(f"{self.model}  <{self.sysname}>  sn: {barcode}")
            choice = input(
                "RESET — очистить logfile и сбросить маршрутизатор, "
                "Enter — пропустить: "
            ).strip()

            if choice != "RESET":
                progress("Пропущен оператором")
                return

            progress("Подготовка сброса")
            self.reset(progress)
            
            

            

        except (ValueError, TimeoutError, RuntimeError) as error:
            progress(f"{stage}. Остановлено: {error}")

        except (KeyboardInterrupt, EOFError, OSError):
            progress(stage + ". Прервано, результат этапа неизвестен")
            raise