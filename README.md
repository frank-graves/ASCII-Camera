# ASCII Camera

Conversor de video en tiempo real a arte ASCII con salida directa a **terminal**, **ventana gráfica** y **cámara virtual**.  
Diseñado bajo una filosofía **100% FOSS**, **local-first** y de **superficie mínima**: todo el procesamiento ocurre en RAM, sin sockets de red, sin escritura a disco y con cero telemetría.

---

## Arquitectura y Optimización

El objetivo es sostener **30–60 FPS** en Python sin sobrecarga del *garbage collector* ni bucles por píxel:

* **Zero-loop por píxel (NumPy):** Mapeo de luminancia (`0–255`) mediante una **LUT (Look-Up Table)** de 256 bytes precalculada al inicio (`O(1)` en C).
* **Modo Terminal (`--mode terminal`):** Buffer contiguo `uint8` de forma `(filas, cols + 1)` con salto de línea fijo en la última columna. Se vuelca el frame completo con una única llamada `sys.stdout.buffer.write()`. En Windows 10 habilita secuencias VT100 directo vía `ctypes` (`SetConsoleMode`) sin dependencias tipo `colorama`.
* **Modos Ventana y Cámara Virtual (`window` / `vcam`):** En lugar de llamar a `cv2.putText()` en cada carácter (cuello de botella severo), al arrancar se pre-renderiza un **Font Atlas** `(N_chars, cell_h, cell_w)` en memoria y cada frame se ensambla en una operación vectorizada (`atlas[indices].swapaxes(1, 2).reshape(...)`).
* **Captura de baja latencia:** Fuerza `FOURCC=MJPG` (necesario para desbloquear 60 FPS en cámaras USB 2.0) y `CAP_PROP_BUFFERSIZE=1` para evitar frames encolados.
* **Minimización de datos:** En modo terminal captura a `640x480` y reduce primero a escala de grises antes de redimensionar (`INTER_AREA`, 3x menos ancho de banda).

---

## Superficie de Ataque y Dependencias

Solo utiliza 3 paquetes FOSS auditables (y `pyvirtualcam` se importa únicamente si se invoca `--mode vcam`):

| Paquete | Licencia | Función |
| :--- | :--- | :--- |
| `numpy` | BSD-3-Clause | LUT, manipulación matricial y Font Atlas |
| `opencv-python` | Apache 2.0 | Captura de cámara/video y escalado SIMD (`cv2`) |
| `pyvirtualcam` | MIT | Puente opcional hacia el driver de cámara virtual |

*Nota sobre privacidad:* No solicita permisos de red, no guarda buffers en disco ni mantiene caché persistente. La fuente sintética (`--source demo`) opera íntegramente mediante cálculo matricial en RAM.

---

## Instalación Reproducible

Probado en **Windows 10** con **Python 3.13** (compatible con Linux/macOS para `terminal` y `window`).

```powershell
# 1. Crear y activar entorno virtual aislado
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependencias
pip install -r requirements.txt
```

Para builds estrictamente reproducibles una vez validado el entorno:
```powershell
pip freeze --require-virtualenv > requirements.lock.txt
```

### Prerrequisito para Modo Cámara Virtual (`vcam`)

Windows no permite crear cámaras virtuales puramente desde espacio de usuario; se requiere un driver DirectShow/Virtual Camera registrado en el sistema:

* **Opción minimalista (recomendada):** [**Unity Capture**](https://github.com/schellingb/UnityCapture) (Dominio Público / Unlicense). Clonar/extraer en una ruta permanente (ej. `C:\Tools\UnityCapture`) y ejecutar `Install\Install.bat` como Administrador. *(No eliminar la carpeta luego, Windows carga la DLL desde esa ruta).*
* **Alternativa:** **OBS Studio v28+** (GPLv2). Basta con tenerlo instalado para exponer `OBS Virtual Camera`.
* **En Linux:** Instalar el módulo de kernel `v4l2loopback` (GPLv2).

---

## Uso

### Inspeccionar dispositivos disponibles
```powershell
python .\main.py --list-cams
```

### 1. Modo Terminal
Ideal para consumo mínimo de recursos y sesiones sin entorno gráfico:
```powershell
# Con cámara física 0 a 60 FPS, tinte verde y modo espejo
python .\main.py -m terminal --cam 0 --fps 60 --tint green --mirror

# Sin cámara física (generador matemático local)
python .\main.py -m terminal --source demo --fps 60 --tint green
```

### 2. Modo Ventana
Renderizado gráfico mediante Font Atlas vectorizado (`Q` o `ESC` para salir):
```powershell
# Color RGB real desde la fuente a 60 FPS
python .\main.py -m window --source demo --fps 60 --color

# Desde un archivo de video local en bucle
python .\main.py -m window --source .\video.mp4 --fps 30 --color
```

### 3. Modo Cámara Virtual (`vcam`)
Expone el stream ASCII como cámara web estándar para Discord, OBS, Zoom o navegadores WebRTC:
```powershell
# Salida 1280x720 a 30 FPS con vista previa local
python .\main.py -m vcam --source demo --fps 30 --width 1280 --height 720 --color --preview

# Desde cámara física, sin ventana preview (menor uso de CPU)
python .\main.py -m vcam --cam 0 --fps 30 --tint green --mirror
```

---

## Referencia CLI

| Flag | Default | Descripción |
| :--- | :--- | :--- |
| `--list-cams` | `False` | Sondea índices `0..7` y verifica si entregan señal real |
| `-m`, `--mode` | `terminal` | Modo de salida: `terminal`, `window` o `vcam` |
| `-s`, `--source` | `None` | Fuente explícita: `demo`, ruta a video (`.mp4`, etc.) o índice |
| `-c`, `--cam` | `0` | Índice de cámara si no se especifica `--source` |
| `--fps` | `30` | Framerate objetivo (`30`, `60`, etc.) |
| `--width` / `--height` | `1280` / `720` | Resolución de salida para `window` y `vcam` |
| `--cell` | `8` | Ancho de celda en píxeles (alto = `cell * 2`) en `window`/`vcam` |
| `--tint` | `white` | Tinte monocromo: `white`, `green`, `amber`, `cyan` |
| `--color` | `False` | Usa colores RGB reales de la fuente (`window` / `vcam`) |
| `--invert` | `False` | Invierte el mapeo de luminancia (útil para fondos claros) |
| `--mirror` | `False` | Volteo horizontal (modo espejo) |
| `--chars` | ` .:-=+*#%@` | Paleta ASCII ordenada de menor a mayor densidad visual |
| `--backend` | `auto` | Backend OpenCV: `auto` (`dshow` en Windows), `dshow`, `msmf` |
| `--preview` | `False` | Abre ventana de vista previa local mientras transmite en `vcam` |

---

## Solución de Problemas Conocidos

* **Pantalla llena de un solo carácter (ej. `+++++`) o cierre inmediato en `window`:** Suele ocurrir con sensores tapados, dañados o dispositivos virtuales vacíos que reportan `-1 FPS` y cortan el stream tras el primer frame. Verificar con `--list-cams` o probar con `--source demo`.
* **La cámara USB no pasa de 15–30 FPS al pedir `--fps 60`:** Algunas cámaras antiguas no soportan `1280x720 @ 60` por `DSHOW`. Probar `--backend msmf` o reducir la resolución.
* **Warnings `[ WARN:... ] global cap.cpp` al listar cámaras:** OpenCV emite logs al sondear índices sin hardware. Para silenciarlos por completo en tiempo de carga, definir `OPENCV_LOG_LEVEL=SILENT` antes de ejecutar o antes de importar `cv2`.

---

## Licencia

Código fuente del proyecto bajo licencia **MIT**.  
Las librerías de terceros conservan sus respectivas licencias FOSS.