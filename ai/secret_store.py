"""系统凭据存储：优先使用操作系统凭据库，不把 API Key 写入数据库明文。"""
import keyring

SERVICE_NAME = "WorldSystem"

class SecretStore:
    def set_secret(self, key: str, value: str) -> None:
        if value:
            keyring.set_password(SERVICE_NAME, key, value)

    def get_secret(self, key: str) -> str | None:
        return keyring.get_password(SERVICE_NAME, key)

    def delete_secret(self, key: str) -> None:
        try:
            keyring.delete_password(SERVICE_NAME, key)
        except keyring.errors.PasswordDeleteError:
            pass
