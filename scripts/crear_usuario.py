"""Alta o cambio de clave de un usuario de la interfaz.
Uso: python scripts/crear_usuario.py <nombre> <rol> <clave>
Roles: administrador | operador | usuario. Las claves se guardan con
PBKDF2-SHA256 y sal aleatoria; nunca en claro."""
import hashlib
import json
import os
import sys
from pathlib import Path

F = Path(__file__).resolve().parent.parent / "config" / "usuarios.json"


def alta(nombre, rol, clave):
    assert rol in ("administrador", "operador", "usuario"), "rol no válido"
    datos = json.loads(F.read_text(encoding="utf-8")) if F.exists() else {"usuarios": {}}
    sal = os.urandom(16)
    datos["usuarios"][nombre] = {"rol": rol, "sal": sal.hex(),
                                 "hash": hashlib.pbkdf2_hmac("sha256", clave.encode(), sal, 200_000).hex()}
    F.write_text(json.dumps(datos, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"usuario {nombre} ({rol}) guardado en {F.name}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    alta(*sys.argv[1:])
