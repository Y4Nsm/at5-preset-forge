# at5-preset-forge

[![CI](https://github.com/Y4Nsm/at5-preset-forge/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)

*Read this in English: [README.md](README.md)*

**Compilador determinístico de YAML para `.at5p`, codec VST3 e bancada DSP de engenharia de timbre para AmpliTube 5.**

Criado para guitarristas, produtores e engenheiros de mixagem: defina cadeias de sinal em YAML legível, audite timbres com métricas reais de DSP ou automatize a calibração via CLI ou MCP (`at5-forge-mcp`) — **com renderização 100% real no DSP do AmpliTube 5 e zero áudio gerado por IA**.

---

## Principais Recursos

- **Blueprints em YAML (`03-at5-blueprint.yaml`):** Monte rigs usando slugs legíveis em vez de editar XML manualmente ou memorizar GUIDs de 36 caracteres.
- **Compilador `Version="2"` e Codec VST3 de 6 Camadas:** Round-trip completo de `VC2!` / `<IComponent>` / Base64 LSB-first do JUCE / `VstW` / `CcnK` / `FBCh` / `ValueTree` binário (`writeCompressedInt` de 1–4 bytes acima de `65.535 B` e strings UTF-8) / `JUCEPrivateData`, além de instalação atômica de `.at5p` + `Presets.db`.
- **Daemon VST3 Isolado (`at5-forge daemon`):** Roda `AmpliTube 5.vst3` em subprocesso protegido por Job Object / process group com saída rápida via `os._exit(0)`, settle assíncrono via pump Win32 (`>= 1,5 s`), cache SHA-256 de renders e canário anti-demo-hiss.
- **Motor DSP de Guitarra (`at5_forge.dsp`):**
  - Ancoragem por percentil 99 do captador (`single_coil_vintage`, `humbucker_paf`, `humbucker_high_output`, `active_emg`).
  - Guarda de DC (`10 Hz` HPF) + compensação de latência reportada e refinamento `±15 ms`.
  - 8 bandas Parseval contíguas (`20 Hz` a Nyquist), `Fizz-to-Bite`, detecção de picos *whistle* (`2.2-9 kHz`), piso ultrassônico (`<-32 dB` contra cab bypassado), *palm-mute tightness* por Bessel 2ª ordem + Schroeder T15 (`Flub Ratio`), detector anti-Goodhart *Gate-Cliff*, THD/Par-Ímpar de-cabbed via varredura Farina, IMD, `CR_eff`, `dBTP`, correlação mono, delta cepstral dual-mic e `profile-ref` consciente de double-tracking (`rho_LR < 0.35`).
- **Calibrador em Duas Passagens (`Dry-Core` -> `Wet-Rig`):** Stage 1A (ganho/pré-OD sem gate), Stage 1B (bisseção 5 passos do Noise Gate), Stage 1C (Jacobiano Ridge do tone-stack), Stage 2 (grade grosso-fina VIR passo `>= 0.06` + guarda cepstral + pós-EQ limitado) e Stage 3 (FX molhados, DRR, janela LFO `>= 2,5 s`, trim de True Peak `<= -1,0 dBTP`) com rollback em `.forge-history/best.yaml`.
- **Servidor MCP (`at5-forge-mcp`):** Expõe 6 ferramentas progressivas via stdio JSON-RPC 2.0.

---

## Instalação

```bash
# CLI principal + motor DSP offline + calibrador mock
pip install at5-preset-forge

# Com renderização real no VST3 via Pedalboard
pip install "at5-preset-forge[render]"
```

---

## Início Rápido (100% CS Free)

Três workspaces prontos para **AmpliTube 5 CS Free** estão incluídos em [presets/](presets/):
- [`presets/cs-free-brit-crunch/`](presets/cs-free-brit-crunch/)
- [`presets/cs-free-edge-clean/`](presets/cs-free-edge-clean/)
- [`presets/cs-free-tight-high-gain/`](presets/cs-free-tight-high-gain/)

```bash
# 1. Construa o inventory.json local
#    (adicione --probe-auth para testar licenças via /canary e --fetch-di para baixar a suíte DI real MIT / TONE3000)
at5-forge init --probe-auth --fetch-di

# 2. Consulte modelos progressivamente (sem estourar contexto)
at5-forge inventory summary --json
at5-forge inventory search --category amp --query "brit|800" --limit 10 --json
at5-forge inventory inspect brit-8000 --json

# 3. Crie um novo workspace de preset
at5-forge new-preset meus-timbres/brit-lead --name "Brit Lead"

# 4. Valide o blueprint contra seu inventário local
at5-forge validate meus-timbres/brit-lead/03-at5-blueprint.yaml --json

# 5. Audite e calibre contra o AmpliTube 5.vst3 (ou --mock offline)
at5-forge auto-test presets/cs-free-brit-crunch --calibrate --write-blueprint --json

# 6. Instale no AmpliTube 5 (Presets/ + Presets.db)
at5-forge install presets/cs-free-brit-crunch/03-at5-blueprint.yaml
```

---

## Integração MCP (`at5-forge-mcp`)

```json
{
  "mcpServers": {
    "at5-preset-forge": {
      "command": "at5-forge-mcp"
    }
  }
}
```

Ferramentas expostas: `at5_inventory_query`, `at5_new_preset`, `at5_validate`, `at5_compile_or_install`, `at5_profile_reference` e `at5_auto_test`.

---

## Aviso Legal e Clean-Room

`at5-preset-forge` é um projeto open-source independente sob licença [MIT](LICENSE), sem afiliação ou patrocínio da IK Multimedia. Todas as marcas pertencem aos seus respectivos titulares. Este repositório **nunca** acessa arquivos criptografados de som/IR ou arquivos de licença/autorização, e **nunca** distribui presets proprietários (`.at5p`/`.at4p`), áudio de terceiros ou tabelas estáticas de GUIDs.
