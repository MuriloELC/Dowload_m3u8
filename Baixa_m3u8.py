"""
homolog 
Uso:
  python Baixa_m3u8.py --input urls.txt --outdir .\video
  # opcionalmente, se quiser forçar o Referer (normalmente desnecessário pois vem do portal):
  # --referer https://portal.com.br

Dicas:
- Coloque em urls.txt as URLs da AULA do portal.com.br (aquela que você abriu e viu o iframe).
- Como estamos navegando pelo portal, o Referer correto será enviado automaticamente.
- Se o portal exigir login, use seu Chrome normal: passamos o mesmo perfil para o Selenium.
"""

import argparse
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Optional, List

from seleniumwire import webdriver
from seleniumwire.utils import decode as sw_decode
from selenium.webdriver.chrome.service import Service as ChromeService
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

M3U8_RE = re.compile(r"\.m3u8(\?.*)?$", re.IGNORECASE)

# Ajuste aqui se seu perfil do Chrome tiver um nome diferente
def guess_chrome_profile() -> str:
    base = os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")
    # 'Default' é o perfil padrão; altere para 'Profile 1' etc., se necessário.
    return os.path.join(base, "Default")

def launch_browser(headless: bool = False, profile_path: Optional[str] = None) -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    if headless:
        # headless "novo" — melhora compatibilidade com mídia
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--autoplay-policy=no-user-gesture-required")
    options.add_argument("--mute-audio")   # evita barulho ao dar play
    options.add_argument("--disable-features=SameSiteByDefaultCookies,CookiesWithoutSameSiteMustBeSecure")

    # Usa seu perfil do Chrome (mantém sua sessão/login do portal)
    if profile_path and os.path.isdir(profile_path):
        options.add_argument(f"--user-data-dir={os.path.dirname(profile_path)}")
        options.add_argument(f"--profile-directory={os.path.basename(profile_path)}")

    # selenium-wire options (padrão)
    sw_options = {
        'verify_ssl': True,
        # pode acrescentar proxy, se precisar
    }

    driver = webdriver.Chrome(
        service=ChromeService(ChromeDriverManager().install()),
        options=options,
        seleniumwire_options=sw_options
    )
    driver.set_page_load_timeout(60)
    driver.set_window_size(1280, 900)
    return driver

def wait_for_iframe_and_play(driver, timeout: int = 30) -> None:
    # iframe do Panda costuma ter id começando com 'panda-'
    iframe = WebDriverWait(driver, timeout).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "iframe[id^='panda-'], iframe[src*='pandavideo.com.br']"))
    )
    driver.switch_to.frame(iframe)

    # O player geralmente cria um overlay clicável; clicamos na área do player para disparar o 'play'
    # Tenta um seletor amplo:
    try:
        clickable = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "body, div, video, #root, .vjs-big-play-button, .plyr, .video-js"))
        )
        clickable.click()
    except Exception:
        # fallback: clique no centro da tela
        driver.execute_script("document.body.click();")
    time.sleep(2)  # dá tempo do XHR do HLS disparar

def find_m3u8_in_requests(driver) -> Optional[str]:
    # varre as requisições recentes em busca de .m3u8
    for req in driver.requests:
        try:
            if req.response and req.url and M3U8_RE.search(req.url):
                # prioridade para master playlists
                if "master" in req.url or "playlist" in req.url:
                    return req.url
        except Exception:
            continue
    # se não achou master, tenta qualquer .m3u8
    for req in driver.requests:
        try:
            if req.response and req.url and M3U8_RE.search(req.url):
                return req.url
        except Exception:
            continue
    return None

def run_ffmpeg(m3u8: str, out_path: Path, referer: Optional[str]) -> bool:
    headers = []
    if referer:
        headers.append(f"Referer: {referer}")
    headers.append("User-Agent: Mozilla/5.0")
    headers_arg = "\r\n".join(headers) + "\r\n"

    cmd = ["ffmpeg", "-y", "-headers", headers_arg, "-i", m3u8, "-c", "copy", str(out_path)]
    print(f"[+] ffmpeg: baixando -> {out_path.name}")
    try:
        subprocess.run(cmd, check=True)
        print(f"[+] Concluído: {out_path}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"[!] ffmpeg falhou: {e}")
        return False

def process_url(driver, url: str, outdir: Path, referer: Optional[str], prefix: Optional[str]) -> None:
    print(f"\n=== ABRINDO: {url}")
    driver.scopes = ['.*']  # captura tudo
    driver.requests.clear()

    driver.get(url)
    # garante que o portal carregou e injetou o iframe
    try:
        wait_for_iframe_and_play(driver, timeout=40)
    except Exception as e:
        print(f"[!] Não achei o iframe do Panda nessa página: {e}")
        return

    # espera as requisições .m3u8 aparecerem
    m3u8 = None
    for _ in range(15):  # ~15s polling
        m3u8 = find_m3u8_in_requests(driver)
        if m3u8:
            break
        time.sleep(1)

    if not m3u8:
        print("[!] Não capturei .m3u8. Possíveis causas: play não disparou, bloqueio de autoplay, DRM, ou o player usa worker/fetch ofuscado.")
        return

    print(f"[i] Capturado .m3u8: {m3u8}")
    base_name = prefix or "aula"
    out_path = outdir / f"{base_name}_{int(time.time())}.mp4"
    run_ffmpeg(m3u8, out_path, referer=referer or "https://portal.com.br")

def main():
    ap = argparse.ArgumentParser(description="Captura .m3u8 dentro do portal (via Selenium) e baixa com ffmpeg.")
    ap.add_argument("--input", "-i", required=True, help="Arquivo com URLs do PORTAL (uma por linha) OU uma única URL.")
    ap.add_argument("--outdir", "-o", default="./aulas", help="Diretório de saída")
    ap.add_argument("--referer", help="Força Referer para ffmpeg (default: https://portal.com.br)")
    ap.add_argument("--prefix", help="Prefixo do nome do arquivo (default: 'aula')")
    ap.add_argument("--headless", action="store_true", help="Roda Chrome em modo headless")
    ap.add_argument("--profile", help="Caminho completo para a pasta do perfil do Chrome (usa sua sessão/logins).")
    args = ap.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    profile_path = args.profile or guess_chrome_profile()
    driver = launch_browser(headless=args.headless, profile_path=profile_path)

    try:
        # carrega URLs
        inpath = Path(args.input)
        if inpath.exists():
            urls = [ln.strip() for ln in inpath.read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.strip().startswith("#")]
        else:
            urls = [args.input.strip()]

        for u in urls:
            process_url(driver, u, outdir, referer=args.referer, prefix=args.prefix)
    finally:
        driver.quit()

if __name__ == "__main__":
    main()
