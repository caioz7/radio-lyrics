# radio-lyrics

> 🇧🇷 Português · [🇺🇸 English](#english)

Letra **sincronizada** no terminal do que está tocando: rádio online, mpv, Spotify, YouTube, qualquer coisa que saia na caixa de som.

| Com o mpv | Com o Spotify |
|:---:|:---:|
| <img src="assets/demo-mpv.gif" alt="radio-lyrics acompanhando uma música tocada no mpv" width="400"> | <img src="assets/demo-spotify.gif" alt="radio-lyrics acompanhando uma música tocada no Spotify" width="400"> |

```
♪ The Trooper (1998 Remaster) — Iron Maiden 1:39/4:12
The smell of acrid smoke and horses' breath
As I plunge on into certain death, oh, oh
The horse, he sweats with fear, we break to run      ← linha atual
The mighty roar of the Russian guns
```

## Por quê?

Ferramentas como [sptlrx](https://github.com/raitonoberu/sptlrx) sincronizam a letra pelo tempo que o player informa. Com **rádio** isso não funciona: o player sabe há quanto tempo o stream está aberto, não em que ponto da música está.

O `radio-lyrics` resolve isso **ouvindo** o áudio:

1. Grava 10s do som do sistema (monitor do PipeWire/PulseAudio, igual o `cava`).
2. Identifica a música com o Shazam, que também diz **em que segundo da música** o trecho está.
3. Busca a letra sincronizada (`.lrc`) no [lrclib.net](https://lrclib.net).
4. Acompanha linha a linha e reconfere a cada 30s pra corrigir a deriva e pegar a troca de música.

Locutor ou vinheta? Ele mantém a música atual até ela acabar e volta a ouvir.

### Escutando só um programa (`--app`)

Com `--app`, ele escuta **apenas** aquele programa, como o mpv, o Spotify ou o navegador, e não o som do sistema inteiro. Notificações, Discord ou outro vídeo tocando ao mesmo tempo não atrapalham mais.

Se o programa informar a música pelo **MPRIS** (o mesmo sistema dos controles de mídia do KDE/GNOME), como Spotify, Elisa, VLC ou YouTube no navegador, o `radio-lyrics` usa direto o título e a **posição exata**. Assim a sincronia fica perfeita, pausas e avanços são percebidos na hora e o Shazam não é necessário. Isso só vale quando a duração informada pelo player bate com a do lrclib. Caso contrário, por exemplo num vídeo com introdução ou numa rádio, ele volta automaticamente pro Shazam ouvindo o áudio do programa.

## Requisitos

- Linux com **PipeWire** (com `pipewire-pulse`) ou **PulseAudio**
- `ffmpeg` e `pactl` (`sudo apt install ffmpeg pulseaudio-utils`)
- Para `--app`: PipeWire (`pw-record`, `pw-dump`) e `busctl` (systemd)
- Python ≥ 3.10

## Instalação

```bash
pipx install git+https://github.com/SEU_USUARIO/radio-lyrics
# ou
uv tool install git+https://github.com/SEU_USUARIO/radio-lyrics
```

## Uso

```bash
radio-lyrics                                   # escuta o som do sistema todo
radio-lyrics --apps                            # lista o que está tocando
radio-lyrics --app mpv                         # só o mpv (ex.: tua rádio)
radio-lyrics --app spotify                     # Spotify, via MPRIS
radio-lyrics --app firefox                     # YouTube no Firefox
radio-lyrics --offset 1.5                      # letra 1,5s adiantada
radio-lyrics --interval 20                     # reconfere a música a cada 20s
radio-lyrics --device alsa_output.xxx.monitor  # outra fonte de áudio
```

As mensagens aparecem em português quando o sistema está em `pt_*` (variável `LANG`) e em inglês nos outros casos.

| Tecla | Ação |
|---|---|
| `+` / `-` | adianta / atrasa a letra em 0,5s |
| `q` | sai |

Dica: rode num painel ao lado do `cava` (tmux, Konsole dividido, kitty…).

## Limitações

- Sem `--app`, escuta **todo** o som do sistema: vídeo e rádio ao mesmo tempo confundem o reconhecimento.
- No navegador, o PipeWire enxerga o navegador inteiro, não cada aba.
- Músicas fora do catálogo do Shazam ou sem letra no lrclib aparecem só com o título, ou nem isso.
- Quando só existe letra não sincronizada, ela rola proporcionalmente à duração.

## Aviso

O reconhecimento usa a biblioteca [shazamio](https://github.com/shazamio/ShazamIO), que acessa uma **API não oficial** do Shazam. Ela pode parar de funcionar a qualquer momento. Este projeto não tem relação com a Apple/Shazam nem com o lrclib. As letras são buscadas na hora e não são distribuídas por este projeto.

## Licença

[MIT](LICENSE)

<sub>Script criado com apoio do Claude, se tiver alguma reclamação fale com ele ;)</sub>

---

<a name="english"></a>
## 🇺🇸 English

**Synced lyrics in your terminal for whatever is playing**, including **internet radio**, where player-based tools (like sptlrx) can't sync because the player only knows the stream time, not the song position.

| With mpv | With Spotify |
|:---:|:---:|
| <img src="assets/demo-mpv.gif" alt="radio-lyrics following a song played in mpv" width="400"> | <img src="assets/demo-spotify.gif" alt="radio-lyrics following a song played in Spotify" width="400"> |

How it works: it records 10s of system audio (PipeWire/PulseAudio monitor), identifies the song and the **offset inside the song** via Shazam, fetches synced lyrics from [lrclib.net](https://lrclib.net), and follows along, re-checking every 30s.

**Listen to a single app with `--app`** (mpv, spotify, firefox, vlc…): only that app's audio is captured via PipeWire, so other sounds don't get in the way. If the app reports the track over **MPRIS** (Spotify, Elisa, VLC, browsers…) and its length matches the lyrics on lrclib, its title and **exact position** are used directly: perfect sync, pause/seek aware, no Shazam needed. Otherwise it falls back to Shazam on that app's audio. Use `--apps` to see what's playing.

**Requirements:** Linux with PipeWire or PulseAudio, `ffmpeg`, `pactl`, Python ≥ 3.10. For `--app`: PipeWire (`pw-record`, `pw-dump`) and `busctl`.

```bash
pipx install git+https://github.com/SEU_USUARIO/radio-lyrics
radio-lyrics [--app NAME] [--apps] [--offset SECONDS] [--interval SECONDS] [--device SOURCE]
```

Keys: `+`/`-` shift lyrics by 0.5s, `q` quits. On-screen messages follow your locale (Portuguese for `pt_*`, English otherwise).

**Disclaimer:** song recognition relies on [shazamio](https://github.com/shazamio/ShazamIO), which uses an **unofficial** Shazam API and may break at any time. Not affiliated with Apple/Shazam or lrclib. Lyrics are fetched on the fly and not distributed by this project.

License: MIT.

<sub>Script created with the help of Claude. Any complaints? Take them up with Claude ;)</sub>
