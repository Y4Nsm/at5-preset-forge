# Plano Mestre de Análise, Arquitetura e Roadmap — `at5-preset-forge`

Este documento consolida o levantamento empírico local realizado no **AmpliTube 5** nesta máquina Windows, as lições arquiteturais e de CI transferidas do `sd3-preset-forge`, as fronteiras clean-room/legais e a revisão adversarial de **27 falhas críticas** identificadas por 3 revisores especializados (Codec/VST3 Runtime, Guitar DSP/Calibração e Arquitetura OSS/Harness). O objetivo é servir como contrato técnico completo da **Fase 0** até o **Milestone 4**, sem atalhos, omissões ou premissas implícitas.

---

## 1. Mapeamento Empírico Local (Ground Truth Verificado nesta Máquina Windows)

### 1.1 Caminhos Locais Confirmados
| Componente | Caminho Verificado | Observações Empíricas |
| :--- | :--- | :--- |
| **Novo Repositório Alvo** | `<WORKSPACE>/at5-preset-forge` | Pasta dedicada e independente do `sd3-preset-forge` |
| **Plugin VST3** | `C:\Program Files\Common Files\VST3\AmpliTube 5.vst3` | `62.973.952` bytes; `is_effect=True`, `is_instrument=False`, 17 parâmetros VST3 genéricos expostos ao host |
| **Instalação Standalone/App** | `C:\Program Files\IK Multimedia\AmpliTube 5` | Contém `AmpliTube 5.exe`, `AmpliTube 5.pak` (`1.496.612.758` bytes, arquivo `IKMPAK\x03` **não criptografado** com `59.983` entradas), `AmpliTube 5.app.pak` (`936.890.644` bytes, arquivos `.cry` criptografados — **PROIBIDO TOCAR**), e PDFs oficiais |
| **Dados e Presets do Usuário** | `<USER_HOME>\Documents\IK Multimedia\AmpliTube 5\` | `Presets/` (**588 `.at5p` + 2.106 `.at4p`**), `Presets.db` (SQLite `1.507.328` bytes, `2.694` linhas em `pXcPresets`), `ProgramChangePresetList.ik`, `Custom IR/`, `Models/`, `Songs/`, `ToneNet/` |
| **Configurações AppData** | `<USER_HOME>\AppData\Roaming\IK Multimedia\AmpliTube 5\settings.properties` | Contém `<GlobalPreferences GearVisibilityMode="0"/>` (exibe simultaneamente gear licenciado e não licenciado do Custom Shop) |

### 1.2 Descobertas Empíricas de Runtime VST3 e Codec `raw_state`
1. **Latência de Load vs. Velocidade de Renderização:**
   - `pedalboard.load_plugin("AmpliTube 5.vst3")` (cold load): **`56,16 s`**.
   - Renderização estéreo de `1 s` em memória (`44.1 kHz`): **`106,4 ms`** (~500x mais rápido que cold load).
   - **Conclusão arquitetural obrigatória:** execução via daemon residente persistente é mandatória para qualquer loop de calibração ou suíte de testes.
2. **Envelopamento de 6 Camadas do `plugin.raw_state` (`17.545` bytes no estado inicial):**
   - **Camada 1 (Outer VST3 State):** Magic `VC2!` + `u32 LE` (`0x4480` = `17.536` bytes, tamanho do XML externo) + `\x00` final após `</VST3PluginState>`.
   - **Camada 2 (JUCE VST3 Wrapper XML):** `<?xml version="1.0" encoding="UTF-8"?> <VST3PluginState><IComponent>...</IComponent></VST3PluginState>`.
   - **Camada 3 (JUCE Non-Standard Base64):** `MemoryBlock::toBase64Encoding()` no formato `<tamanho_decimal_bruto>.<payload_LSB_first>` usando o alfabeto `.ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+` (sem padding `=`). O prefixo `<decimal>.` (`13073.`) é obrigatório para alocação em `fromBase64Encoding`.
   - **Camada 4 (Steinberg Chunk + JUCE FBCh Header):** `VstW` (`u32 BE` count/versão) + `CcnK` (`u32 BE byteSize = 13.049`, total a partir do byte 24 = `13.073`) + `FBCh` (`Atb5` v5.0.1, `u32 BE chunkSize = 12.897`, total a partir do byte 176 = `13.073`).
   - **Camada 5 (JUCE Binary `ValueTree` iniciando no offset `176`):** Nó raiz `'State'` com 3 propriedades via `writeCompressedInt` (`ptype=8` / string NUL-terminada; `varMarker_String` usa tamanho UTF-8 + `1` byte para `\x00`):
     - `PresetData` (`12.608` bytes no default)
     - `Panels` (`VC2!` interno + `<Panels GearVisibilityMode="0"/>`)
     - `GuiScale` (`VC2!` interno + `<GuiScale ScaleRatioWidth="1.0" ScaleRatioHeight="1.0"/>`)
   - **Camada 6 (Trailer Host):** `JUCEPrivateData\x00...\x01\x01Bypass\x00...JUCEPrivateData` (carrega o estado de Bypass do wrapper VST3 ao host).
   - **Restrição numérica crítica de `writeCompressedInt`:** alterna de 2 bytes (`0x02 <u16 LE>`) para 3 bytes (`0x03 <u24 LE>`) em **65.535 bytes**. Qualquer preset populado com automação ou metadados pode cruzar 64 KB; logo, o codec precisa recomputar todos os **6 comprimentos aninhados em conjunto** (nunca patching por offset fixo).
3. **Diferença Crítica `<Preset>` (disco) vs. `<Program>` (`raw_state`):**
   - Arquivos `.at5p` no disco usam tag raiz `<Preset Version="..." Format="at5p" GUID="..." PresetBPM="120" ProgramChange="-1">`.
   - Injetar `<Preset>` diretamente em `PresetData` dentro do `raw_state` falha silenciosamente: o plugin ignora o payload e permanece no timbre `Default` (`rms=0.1674`, `centroid=419 Hz` idênticos entre Clean, Distortion e Heavy).
   - Quando convertido para `<Program Version="..." Format="at5p" GUID="..." PresetName="..." PresetPath="...">` com as tags finais preservadas do template (`<Settings AmpOversampling="1" HighResolution="1" AmpReverbQuality="Real" RoomQuality="Real" CabResolution="High" CabinetGlobalBypass="0" BPMSource="Global" /><Automation Slots="16" /></Program>`), o timbre muda efetivamente na engine DSP do VST3.
   - **Higiene de `PresetPath`:** o `AmpliTube 5.exe` referencia `PresetPath` junto de `Presets` e `.at4p`; o codec deve sanitizar `PresetPath=""` ao injetar no `raw_state` para não vincular ou sujar arquivos arbitrários no disco.
4. **Anomalias Reais Observadas no Windows Durante o Probe:**
   - **Anomalia A (Async VIR/DSP Race + Demo-Mode Noise):** Durante 6 recargas sequenciais de `<Program>`, os runs 3, 4 e 5 caíram para `rms=0.0003` (provável janela de swap assíncrono do VIR/módulos pós-`raw_state`, consistente com `GUILoadComplete="0"` encontrado em **1.605 nós `<Cab>`** no corpus local), enquanto o run 6 (`Limp bizkit - Heavy.at5p`) saltou para `rms=0.0554` / `tail_pk=0.27462` (`~-11 dBFS` na cauda — assinatura clássica de burst de ruído branco de gear não licenciado no Custom Shop ou conclusão tardia de load).
   - **Anomalia B (Deadlock no Teardown da DLL Windows):** Ao finalizar o script Python após `load_plugin("AmpliTube 5.vst3")`, o processo ficou travado por **`> 4m39s`** aguardando destrutores C++ / `FreeLibrary()` sob o Windows OS Loader Lock em `DllMain(DLL_PROCESS_DETACH)`.

### 1.3 Anatomia Completa dos 588 `.at5p` Locais e de `AmpliTube 5.pak`
1. **Existem 3 esquemas distintos em `.at5p` no disco (e o `Version="2"` já elimina a triplicação de mixer!):**
   - **Legado AT4-em-`.at5p` (53 arquivos):** `Version="1"`, apenas **16 tags** (`StompA/B`, `RackA/B`, sem `<Studio>`), `<Chain Preset="0|1|2" StereoInput="0"/>` (`0`=single mono, `1`=dual paralelo, `2`=estéreo), `SpeakerModel` **com hifens** (`a56188a9-a6bc-...`), e `RoomLevel` em ganho **linear** (`0.076923`). **Decisão:** ignorar esses 53 arquivos na extração de schema AT5.
   - **AT5 v1 (411 arquivos):** `Version="1"`, **27 tags** (`Chain`, `Input`, `Tuner`, `StompA1`, `StompA2`, `StompStereo`, `StompB1`, `StompB2`, `StompB3`, `AmpA`, `AmpB`, `AmpC`, `LoopFxA`, `LoopFxB`, `LoopFxC`, `CabA`, `CabB`, `CabC`, `Studio`, `RackA`, `RackB`, `RackC`, `RackDI`, `RackMaster`, `Output`, `MidiAssignments`, `MetaInfo`), `Chain Preset="Chain11|12|13|22"` + `MonoChainDualCab="0|1"` + `DIBeforeAmp="0|1"`, `<Studio>` com **74 atributos**, `SpeakerModel0..3` em **32 hex sem hifens**, e **triplicação inconsistente** de níveis entre `CabA`/`Cab`/`Studio` (ex.: `Shine On Gilmour.at5p` diverge `-4` vs `-1`; `Borg Sex.at5p` diverge `-201` vs `-2`).
   - **AT5 v2 (124 arquivos):** `Version="2"`, mesmas **27 tags**, `CabA` enxuto com apenas **8 atributos** (`Bypass/Mute/CabModel/SpeakerModel0..3/IRDecimation`), `<Cab>` com **16 atributos** (geometria VIR, mics, `RoomType`, `RoomMicType`), `<Studio>` com **100 atributos** como **única fonte da verdade** para níveis/pan/mute/solo/phase/bus/room, sem triplicação. **Decisão:** o compilador do `at5-preset-forge` emitirá exclusivamente **`Version="2"`**.
2. **Detalhes Críticos de Containers, Atributos e Tipografia da IK:**
   - Capacidades exatas por container: `StompA1`, `StompA2`, `StompB1`, `StompB2`, `StompB3` e `RackMaster` possuem **6 slots** (`Stomp0..Stomp5` + `<Slot0>..<Slot5>`); `LoopFxA/B/C` possuem **4 slots**; `StompStereo` possui **3 slots**; `RackA/B/C/DI` possuem **2 slots**.
   - GUID sentinela de slot vazio: `773b8ea7-b54a-4a3c-99df-ffbbf6d29271`.
   - `<Input Input="..."/>` é **ganho linear de entrada** (`0.615265` a `3.29204`, default `1`), **não** roteamento de canal mono/estéreo.
   - `LargePedal="1"` aparece em **37 pedais** em `Stomps.json` (ex.: BigPig, Wah, 10 Band Graphic, EchoMan, EP Tape Echo) — exige verificação de ocupação de slots na Fase 0.
   - Nomes de parâmetros possuem erros de digitação reais da própria IK (`PealReduction`, `NoteReferemce`) que precisam ser preservados literalmente no XML.
   - Grade quantizada do VIR observada nos presets: `Mic0XAxis` em passos de `~1/35` (`0.028571`), `Mic0YAxis` em passos de `~1/37` (`0.027027`), `Mic0Distance` em passos de `~1/70` (`0.014286`), `Mic0Angle` em `[0, 1]`.
3. **Problema da Descoberta de GUIDs e Achado em `AmpliTube 5.pak`:**
   - Nos 535 `.at5p` AT5 modernos, apenas amps carregam consistentemente o nome do modelo no sufixo dos parâmetros (`77/84` amps), enquanto **`83/85` cabs, `30/30` speakers, `13/13` mics, `73/73` stomps, `48/48` racks e `29/29` loop FX não trazem nome nos parâmetros**.
   - `AmpliTube 5.pak` possui índice não criptografado com `GearInfo/{Amps,Cabs,Mics,Racks,RoomMics,Rooms,Speakers,Stomps}.json` (`107` Amps, `103` Cabs, `18` Mics, `44` Racks, `4` RoomMics, `8` Rooms, `31` Speakers, `108` Stomps), mas apresenta **3 armadilhas concretas**:
     1. Trailing commas inválidas em `Mics.json`, `RoomMics.json` e `Rooms.json` (quebram `json.loads()`).
     2. `Speakers.json` usa UUIDs **com hifens**, enquanto XML AT5 exige **32 caracteres hex sem hifens** (`SpeakerModel0..3`).
     3. Cobertura incompleta e sem faixas de parâmetros DSP: `11` GUIDs presentes nos `.at5p` do usuário faltam no `.pak` (estão em pacotes `.app.pak`/`.cry`), e `GearInfo/*.json` não traz os nomes nem os `[min, max]` dos parâmetros DSP XML (unidades variam de `0.00034` amplitude linear a `-60` dB e `6.28` em escala 0–10).
4. **Estrutura de `Presets.db`:**
   - Tabela `pXcPresets` (`2.694` linhas: `2.106` `.at4p` + `588` `.at5p`, 0 faltando em disco).
   - `OriginalFileName` é `UNIQUE` (colação binária case-sensitive em SQLite) usando caminho absoluto Windows com barras invertidas (`<USER_HOME>\Documents\...`).
   - Colunas de FK/lookup não nulas esperadas pelo browser: `ATInstrument=2` (Electric Guitar) e `= 1` ("None") nas demais colunas (`ATInstrumentsType`, `ATPickupType`, `ATPickupPositions`, `ATSoundCharacter`, `ATGenre`, `SongStructureElement`), `Favorite=0`, `UserId=''`, `Product=''`.

---

## 2. Lições Transferidas do `sd3-preset-forge` (Reaproveitar vs. Rejeitar)

| Dimensão | O que Reaproveitar Integralmente | O que Rejeitar / Redesenhar para o AmpliTube 5 |
| :--- | :--- | :--- |
| **Pipeline Geral** | Fluxo em 5 estágios (`init` -> `validate` -> `compile` -> `daemon` -> `calibrate`) + contrato único Pydantic v2 entre validador e compilador + `.forge-history/best.yaml` rollback automático. | Eliminar suposições lineares de sampler: no AT5 o estágio pré-amp é fortemente **não-linear** e dependente de ganho/nível absoluto de entrada. |
| **Arquitetura de Pacotes** | CLI principal (`at5-forge`) + servidor MCP stdio opcional sem dependências pesadas (`at5-forge-mcp`) + templates empacotados via `importlib.resources`. | **Rejeitar módulos monolíticos planos** do `sd3-preset-forge` (ex.: `fx_catalog.py` de 64 KB, `analyze_bounce.py`, `daemon.py`). Usar subpacotes enxutos (`<= 350 LOC`/arquivo) desde o Commit 1. |
| **Inventário e Zero Hallucination** | Regra estrita de nunca inventar gear/parâmetros; `inventory.json` local no diretório de usuário (`platformdirs`), nunca commitado. | **Rejeitar catálogo estático em código Python.** Usar slug canônico 100% orientado a dados (`amp: british-tube-lead-2`), CLI `inventory` em 3 níveis (`summary`, `search`, `inspect <slug>`) e erros `did_you_mean`. |
| **Estímulo de Teste** | Uso de estímulo determinístico segmentado com silêncio prévio e separação limpa entre eventos isolados. | **MIDI não existe como entrada sonora.** Substituir por suíte DI em 2 camadas: probes procedurais sintéticos (CI/canário/Farina/THD) + pack DI real CC0-1.0 versionado fora do Git. |
| **Motor DSP e Calibração** | Escopo fechado por métricas anti-Goodhart, uso de `schroeder_decay_ms` (com guarda de ruído), `detect_ring_peaks` e janela Parseval sem buracos. | **Rejeitar Secant cego no VIR e calibração única com Wet FX ligados.** Separar em Passagem Dry-Core (Stage 1A/1B/1C + Stage 2 grid grosso-fino VIR + detecção cepstral de comb-filter) e Passagem Wet-Rig (Stage 3). |
| **CI e Empacotamento** | Matrix Ubuntu/macOS/Windows × Python 3.11/3.13, `pytest -m "not vst3"`, roda em venv limpo fora da raiz do repo, checagem de higiene/IP. | **Corrigir 3 falhas do SD3:** (1) nunca usar `--no-build-isolation`; (2) rodar **`mypy` obrigatório** no CI desde o Commit 1; (3) no venv isolado fora do repo, executar `new-preset` + `validate` (não apenas `--help`). |
| **Posicionamento do README** | Documentação bilíngue (`README.md` + `README.pt-BR.md`), licença MIT clara e aviso de interoperabilidade/marcas. | **Rejeitar abertura focada só em agentes de IA.** Abrir como compilador YAML + banco de testes DSP para guitarristas (manual ou automatizado com IA como ferramenta, zero áudio gerado por IA). |

---

## 3. Fronteiras Clean-Room, Segurança Legal e Trade-Offs Fechados

### 3.1 Lista de Bloqueio Absoluto (Hard Ban — CI + `AGENTS.md` + `CONTRIBUTING.md`)
1. **Proibição total de `.cry` e `AmpliTube 5.app.pak`:** nunca descriptografar, descompactar, ler ou referenciar arquivos `.cry` ou o pacote principal da aplicação.
2. **Proibição total de licenciamento/DRM:** nunca ler, emular ou modificar arquivos do IK Product Manager, registro de autorizações do Custom Shop, tokens ou fluxos de verificação de licença. Qualquer modelo que falhar no teste de canário em silêncio é apenas marcado `authorized: false` em `inventory.json` local e bloqueado pelo validador por padrão.
3. **Higiene estrita de repositório:** proibido commitar `.at5p`, `.at4p`, `.wav`, `.flac`, `.pak`, `.cry`, `Presets.db`, `inventory.json`, dumps de PDFs comerciais, tabelas estáticas de GUIDs extraídas de binários IK ou caminhos locais pessoais (`<LOCAL_USER_PATH>`). Um teste automático no CI deve falhar caso qualquer padrão proibido exista no tree rastreado pelo Git.

### 3.2 Quatro Trade-Offs Críticos com Decisão Técnica Fechada

1. **Trade-Off 1 — Descoberta de GUIDs (`.at5p` puro vs. leitura local de `GearInfo/*.json` no `AmpliTube 5.pak`):**
   - *Conflito identificado na auditoria:* somente varrendo `.at5p` não é possível nomear ~80% dos Cabs, Speakers, Mics, Stomps e Racks; por outro lado, depender cegamente do `.pak` torna a ferramenta frágil a futuras mudanças de formato da IK e requer cuidado clean-room.
   - *Decisão fechada (Arquitetura em 3 Camadas Locais, Zero Redistribuição):*
     - **Camada A (Sempre ativa, zero `.pak`):** mineração dos `.at5p` 27-tag instalados do usuário + `Presets.db` + auto-reflexão ao vivo via `AmpliTube 5.vst3` (para nomes de parâmetros e valores default exatos).
     - **Camada B (Enriquecimento local opcional padrão no Windows, desativável via `--no-pak`):** leitura local somente-leitura das tabelas `GearInfo/*.json` de `AmpliTube 5.pak` (validando magic `IKMPAK\x03`, limpando vírgulas finais inválidas com regex e removendo hifens de `Speakers.json`) para associar `Guid -> Name / ShortName / ThumbnailName / LargePedal / Impedance`, mantendo o resultado **exclusivamente** no `inventory.json` local da máquina do usuário (nunca commitado nem redistribuído).
     - **Camada C (Verificação ativa):** probe em runtime via daemon VST3 para preencher `params` (via tag vazia `<Amp/>`/`<Slot0/>` se validado na Fase 0) e o flag `authorized: true|false` (via detector de demo-hiss em silêncio).

2. **Trade-Off 2 — Suíte DI de Guitarra (Áudio Sintético vs. DI Real Versionado):**
   - *Conflito:* sinais sintéticos (Karplus-Strong / dente de serra) não possuem ressonância RLC de captador, transiente assimétrico de palheta, inarmonicidade de cordas enroladas nem abafamento seletivo em frequência de palm mute; já commitar WAVs comerciais ou grandes no Git viola IP e infla o histórico.
   - *Decisão fechada (Estratégia DI em 2 Tiers):*
     - **Tier A — Probes Procedurais Zero-Byte em Git (CI + Diagnóstico Técnico):** gerados em tempo de execução via `numpy`/`scipy` (`silence_canary` 8–10 s, `tech_sine_440`, `tech_imd_440_550`, `tech_farina_sweep` a `-42 dBFS` linear, e renderer sintético de teste `tests/fakes/mock_amp.py` de ~60 linhas para CI offline). Nunca usados para calibrar timbre musical.
     - **Tier B — Corpus DI Real CC0-1.0 (`< 8 MB` em GitHub Release separado + `--di` do usuário):** gravações próprias mono 48 kHz / 24-bit sob licença **CC0-1.0** (`LICENSE-AUDIO.txt`), distribuídas como asset versionado fora do Git principal e baixadas sob demanda via `at5-forge init --fetch-di` com verificação SHA-256 e contrato `di-manifest.json` (timestamps exatos dos segmentos, `pickup_class`, `tuning_root_hz`, `anchor_peak_dbfs`). DIs customizados do usuário são aceitos após validação automática (`SNR > 70 dB`, sem clipping, segmentos válidos).

3. **Trade-Off 3 — Exemplos de Quickstart (`CS Free` vs. `MAX`):**
   - *Decisão:* os 2–3 presets de exemplo incluídos em `presets/` para Quickstart usarão **100% gear gratuito do AmpliTube 5 CS** (`required_tier: "cs_free"`), evitando que 80% dos novos usuários esbarrem em ruído branco de modo demo na primeira execução. Presets extras de demonstração usando pacotes pagos receberão obrigatoriamente `required_tier: "max"` (ou nome da coleção) e aviso no `validate`.

4. **Trade-Off 4 — Corte de Escopo v1 vs. v2+:**
   - **Dentro da v1:** esquema `schema_version: "1.0"` com discriminador explícito `topology: "single_chain_v1"` (cadeia serial `input_gate -> stomp_pre[0..6] -> amp -> loop_fx[0..4] -> cab(speaker, mic_0, mic_1, room) -> rack_post[0..6] -> rack_master[0..6]`), compilador XML **`Version="2"` apenas**, codec completo `raw_state` (6 camadas), inventário 3 níveis por slug, daemon isolado com Job Object Windows + canário demo-hiss, motor DSP 8 bandas + calibração Dry-Core/Wet-Rig com VIR em grid grosso-fino, `profile-ref` consciente de double-tracking, servidor MCP opcional de 6 tools e templates empacotados.
   - **Adiado explicitamente para v2+:** roteamentos paralelos multi-cadeia (`Chain12`, `Chain13`, `Chain22` / wet-dry-wet), modelos TONEX (`.txmp`), importação e remapeamento de IRs de usuário (`Custom IR/`), automação MIDI/expressão, Looper/Recorder, integração ToneNET e otimização de dois gabinetes simultâneos com múltiplos amps.

---

## 4. Fase 0 — Protocolo de Análise Empírica e 7 Gates Go/No-Go

**Regra de Bloqueio:** Nenhuma linha de código de produção do Milestone 1 pode ser escrita antes da execução empírica dos **7 Gates abaixo** nesta máquina Windows e do registro das evidências em `docs/PHASE0-FINDINGS.md`.

### Gate 0.1 — `Version="2"` em `PresetData`, `ValueTree` 64 KB+ e Sanitização de `PresetPath`/`Bypass`
- **Procedimento:** Escrever script temporário no workspace de análise que: (a) lê `<Program><Settings .../></Program>` e `JUCEPrivateData` de um `raw_state` limpo; (b) converte um `.at5p` real de `Version="2"` (dentre os 124 locais) para `<Program PresetName="..." PresetPath="">`; (c) reconstrói o `ValueTree` completo (incluindo `varMarker_String`, UTF-8 não-ASCII e padding > 65.535 bytes para forçar `writeCompressedInt` 3 bytes); (d) re-injeta em `plugin.raw_state`, lê `plugin.raw_state` de volta e renderiza o sinal de teste.
- **Critério de Aprovação (PASS):** Render muda de timbre em relação ao `Default`, `raw_state` lido de volta preserva `Version="2"` sem corrupção, casos `> 65.535` bytes e nomes UTF-8 fazem round-trip exato byte a byte na camada `ValueTree`, e `PresetPath=""` não gera erro nem cria arquivos colaterais.
- **Critério de Pivô (NO-GO):** Se `AmpliTube 5.vst3` rejeitar `Version="2"` dentro de `PresetData` (embora aceite no disco), o compilador v1 emitirá XML no formato `Version="1"` sincronizando obrigatoriamente `CabA` + `Cab` + `Studio`.

### Gate 0.2 — Settle Assíncrono do VIR e Detecção de Demo-Noise do Custom Shop
- **Procedimento:** Alternar entre 4 presets distintos (`Clean`, `Distortion`, `Heavy` e um preset com `Cab` pesado) testando 3 estratégias após `p.raw_state = ...`: (a) `time.sleep(0.5 / 1.0 / 2.0)`; (b) bomba de mensagens Win32 (`PeekMessage`/`DispatchMessage`) na thread do plugin; (c) processamento em loop de blocos silenciosos (`0.1 s` de zeros) + probe curto até 2 renders consecutivos convergirem (`max_abs_diff < 1e-5` e `rms > floor`). Em paralelo, renderizar **`15 s` de silêncio absoluto (`zeros`)** através do `Limp bizkit - Heavy.at5p` (RUN 6) e comparar com 1 modelo comprovadamente licenciado vs. 1 modelo não licenciado.
- **Critério de Aprovação (PASS):** Identificar qual mecanismo elimina 100% da queda `rms=0.0003` em 10 recargas seguidas e em quanto tempo máximo converge (`<= 5 s`), além de confirmar quantitativamente o limiar de Spectral Flatness (Wiener entropy `> 0.6`) e pico de cauda em silêncio (`> -45 dBFS`) para classificar `authorized: false`.
- **Critério de Pivô (NO-GO):** Se nem Win32 pump nem silent-block pumping estabilizar a troca em instância única, usar reciclagem de subprocesso com menor intervalo ou pool quente em vez de reciclagem apenas a cada N recargas.

### Gate 0.3 — Deadlock no Teardown da DLL Windows (`>4m39s`)
- **Procedimento:** Medir tempo real de término de processo Python após carregar `AmpliTube 5.vst3` comparando: (a) saída normal (`sys.exit(0)`); (b) `del plugin; gc.collect()` + bomba Win32 antes do exit; (c) subprocesso trabalhador anexado a Windows **Job Object** (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) finalizando via `os._exit(0)` após fechar sockets e stdout.
- **Critério de Aprovação (PASS):** Subprocesso worker com Job Object + `os._exit(0)` encerra em `< 3,0 s` com **0 processos zumbis** (~1.5 GB RAM) no Gerenciador de Tarefas.
- **Consequência Obrigatória:** Fica proibido carregar `AmpliTube 5.vst3` dentro do processo principal do CLI ou do `pytest`; toda renderização passa exclusivamente pelo worker isolado do daemon.

### Gate 0.4 — Auto-Reflexão de Parâmetros via VST3, `LargePedal="1"` e Roteamento `Chain`
- **Procedimento:** Injetar um `<Program>` com `Model` GUID válido e tags internas vazias (`<Amp/>` e `<Slot0/>`), ler `plugin.raw_state` imediatamente após o settle e verificar se o próprio AmpliTube preenche os nomes canônicos de todos os parâmetros (incluindo `PealReduction`) e seus valores default. Testar também um `Stomp` com `LargePedal="1"` em `Slot5` e confirmar em áudio que em `Chain11` um `AmpB`/`CabB` populado não gera som, validando a necessidade de checagem cruzada no validador.
- **Critério de Aprovação (PASS):** Confirmar comportamento exato do auto-preenchimento (se funcionar, resolve 100% da descoberta limpa de nomes/defaults de parâmetros de Cabs/Stomps/Racks sem tocar em `.cry`!).
- **Critério de Pivô (NO-GO):** Se tags vazias não forem autopreenchidas pelo VST3, a extração de nomes de parâmetros dependerá obrigatoriamente da mineração dos `.at5p` do corpus local + banco de parâmetros conhecidos por template XML, com aviso claro para modelos inéditos sem exemplo local.

### Gate 0.5 — Contrato de Buffer `(1,N)` vs `(2,N)`, Calibração de Entrada (`0 dBFS -> V_rms`), Latência e Determinismo de LFO
- **Procedimento:**
  1. Alimentar `(N,)`, `(1, N)`, `(2, N)` dual-mono (`L=R`) e `(2, N)` só esquerdo (`L=sinal, R=0`) em `Chain11` e `Chain22`, verificando diferença de ganho (`0 dB` vs `-6 dB`) e vazamento entre canais.
  2. Varrer senoide `440 Hz` de `-40 dBFS` a `-3 dBFS` em um amp limpo de referência (`Input="1"`) e plotar THD/compressão para calibrar a referência digital equivalente de entrada do AmpliTube 5.
  3. Medir `plugin.reported_latency_samples` (ou equivalente no `pedalboard`) e latência real via impulso seco vs. processado (para alinhar cortes de DSP sem ceifar o ataque da palheta).
  4. Renderizar duas vezes o mesmo trecho através de um Chorus/Phaser para testar se o LFO reseta no `reset()` / `raw_state` ou roda livre entre renders.
- **Critério de Aprovação (PASS):** Contrato de buffer, offset de latência em samples, curva de calibração de entrada e determinismo (ou tempo mínimo de integração `>= 2.5 s`) de LFO documentados com números exatos em `docs/PHASE0-FINDINGS.md`.

### Gate 0.6 — Quantum da Grade VIR (`X/Y/Distance/Angle`) e Atraso de Fase Dual-Mic
- **Procedimento:** Variar `Mic0XAxis`, `Mic0YAxis`, `Mic0Distance` e `Mic0Angle` em incrementos finos (`0.005`, `0.01`, `0.02`, `0.03`, `0.06`, `0.10`) com um único impulso ou ruído rosa a `-30 dBFS` e medir diferença RMS entre renders sucessivos + lag de correlação cruzada entre `Mic0Distance=0.0` e `Mic0Distance=0.5`.
- **Critério de Aprovação (PASS):** Determinar o menor passo não-nulo que altera efetivamente o IR carregado (confirmando ou refinando o piso de busca `>= 0.06` / 2 quanta) e medir o atraso temporal em samples/ms introduzido por `Mic0Distance` (confirmando física de comb-filtering com `Mic1`).

### Gate 0.7 — Sincronização e Bloqueio do `Presets.db`
- **Procedimento:** Backup somente-leitura de `Presets.db`, copiar um `.at5p` de teste para pasta temporária em `Presets/`, abrir/fechar o `AmpliTube 5.exe` (ou verificar esquema de triggers/índices do SQLite) e inspecionar `SELECT * FROM pXcPresets` antes/depois, além de testar comportamento de lock quando aberto.
- **Critério de Aprovação (PASS):** Definir se `--install` precisa apenas gravar o `.at5p` (quando AT5 auto-indexa no próximo boot) ou executar `UPSERT` SQLite transacional com `BEGIN IMMEDIATE`, `timeout=2.0`, path normalizado Windows e IDs lookup válidos (`ATInstrument=2`, restantes `= 1`), emitindo aviso não-destrutivo se o arquivo estiver travado pelo app aberto.

---

## 5. Arquitetura Modular e Especificação Técnica Completa (`at5_forge`)

### 5.1 Estrutura de Diretórios e Subpacotes (Soft Cap `<= 350 LOC` por arquivo)
```text
<WORKSPACE>/at5-preset-forge/
├── pyproject.toml                  # PEP 621, extras [dev, render, mcp], package-data templates/
├── .github/workflows/ci.yml        # Ubuntu/macOS/Windows x Py3.11/3.13 (ruff, mypy, pytest, clean-venv wheel)
├── .gitignore                      # Bloqueia *.at5p, *.at4p, *.wav, *.flac, *.pak, *.cry, *.db, inventory.json, .forge-history/
├── README.md / README.pt-BR.md     # Abertura para músicos/engenheiros ("manual ou automatizado com IA, zero áudio IA")
├── AGENTS.md / CLAUDE.md           # Contrato operacional enxuto + regras Zero Hallucination / Anti-Goodhart / Clean-Room
├── CONTRIBUTING.md                 # Guia TDD, CI e higiene IP
├── .claude/skills/at5-forge/SKILL.md
├── docs/
│   ├── ANALYSIS-PLAN-AND-ROADMAP.md
│   └── PHASE0-FINDINGS.md          # Preenchido obrigatoriamente ao fim da Fase 0
├── di-suite/
│   ├── di-manifest.json            # Metadados públicos dos segmentos DI (offsets, tuning_root_hz, pickup_class, anchor_peak_dbfs, sha256)
│   └── LICENSE-AUDIO.txt           # CC0-1.0 para o pack de DIs reais hospedado em GitHub Release
├── presets/                        # Exemplos CS Free (required_tier: "cs_free") + templates de referência YAML v1.0
├── at5_forge/
│   ├── __init__.py
│   ├── paths.py                    # platformdirs, descoberta Windows/macOS de VST3/Presets/AppData/PAK
│   ├── constants.py                # Sentinela 773b8ea7..., limites de slots (6/3/4/2/6), calibração empírica da Fase 0
│   ├── codec/
│   │   ├── juce_b64.py             # MemoryBlock::toBase64Encoding (<len>. + LSB-first) + ValueTree (varMarker_String, writeCompressedInt)
│   │   ├── raw_state.py            # Envelope VC2! / <IComponent> / VstW / CcnK / FBCh / Preset <-> Program + Settings/JUCEPrivateData
│   │   └── xml_io.py               # Parser/serializer determinístico para .at5p Version="2"
│   ├── inventory/
│   │   ├── pak_reader.py           # Leitor opcional read-only de IKMPAK\x03 (GearInfo/*.json + trailing-comma fix + speaker de-hyphen)
│   │   ├── corpus_miner.py         # Varredura limpa de .at5p 27-tag + Presets.db (ignora legados 16-tag AT4)
│   │   ├── init_cmd.py             # Constrói inventory.json local + probe de autorização/parâmetros + --fetch-di
│   │   └── query.py                # Busca progressiva em 3 níveis (<500 B summary, <1.5 KB search, inspect <slug>)
│   ├── ir/
│   │   ├── blueprint.py            # Modelos Pydantic v2 (schema_version="1.0", topology="single_chain_v1", knob bindings explícitos)
│   │   ├── targets.py              # 02-spec-targets.yaml (max_warnings, faixas espectrais, CR_eff, tightness, fizz, wet gates)
│   │   └── validator.py            # Validação cruzada vs inventory.json + did_you_mean + checagem Chain/Speaker/License/Slots
│   ├── compiler/
│   │   └── compile_at5p.py         # Compila blueprint + slugs -> XML Version="2" (Studio single source of truth, bypass explícito de slots omitidos)
│   ├── vst3/
│   │   ├── daemon.py               # Servidor HTTP 127.0.0.1 + X-Forge-Token + thread única VST3 + Windows Job Object + os._exit(0)
│   │   ├── worker.py               # Convergence settle do VIR, 0.5s flush pré-roll, SHA-256 skip, canary demo-hiss, reciclagem segura
│   │   └── db_sync.py              # Gravação atômica .at5p + UPSERT seguro em Presets.db no --install
│   ├── dsp/
│   │   ├── probes.py               # Geração zero-byte de silence_canary, 440Hz sine, 440/550 IMD, -42 dBFS Farina sweep
│   │   ├── di_loader.py            # Carregador + verificador de di-manifest.json, ancoragem 99º percentil por pickup_class, alinhamento latência+onset
│   │   ├── metrics.py              # 8 bandas Parseval, Fizz-to-Bite, whistle 2.2-9kHz, Schroeder T15, Flub Ratio, Gate-Cliff, THD/IMD de-cabbed, CR_eff
│   │   ├── profile_ref.py          # Análise de stem isolado consciente de double-tracking (rho_LR < 0.35 -> média espectral L/R, LSD 1/2-oitava)
│   │   └── reports.py              # test-report.json, test-report.md e diagnostic-plots.png
│   ├── calibrate/
│   │   ├── dry_core.py             # Stage 1A (Pre-Drive/Gain sem gate), Stage 1B (Bisseção Dual-Boundary Gate), Stage 1C (Jacobiano Ridge Tone-Stack)
│   │   ├── vir_and_eq.py           # Stage 2 (Grid grosso-fino VIR passo >=0.06, checagem cepstral comb-filter, Post-Cab EQ estritamente limitado)
│   │   ├── wet_rig.py              # Stage 3 (Reabilita time_mod_wet; audita DRR, correlação mono >= -0.15, dBTP <= -1.0, LFO >= 2.5s)
│   │   └── runner.py               # Orquestrador + .forge-history/best.yaml rollback automático
│   ├── cli/
│   │   └── main.py                 # Entrypoint `at5-forge` (subcomandos enxutos)
│   ├── mcp/
│   │   └── server.py               # Servidor stdio JSON-RPC 2.0 `at5-forge-mcp` (6 tools)
│   └── templates/                  # 01-research.md, 02-spec-targets.yaml, 03-at5-blueprint.yaml, 04-calibration-log.md empacotados
└── tests/
    ├── conftest.py                 # Construtores sintéticos de .at5p e ValueTree com GUIDs fictícios (00000000-...-0001)
    ├── fakes/mock_amp.py           # Simulador DSP determinístico de 60 linhas (trim -> tanh -> tone-stack 3-band -> cab 4a ordem -> demo-hiss flag)
    └── test_*.py                   # Pirâmide completa rodando offline sem VST3 + testes @pytest.mark.vst3 locais
```

### 5.2 Contrato de Inventário Progressivo e Prevenção de Alucinação de GUIDs
1. **Slugs Canônicos na YAML (Zero GUIDs manuais):** O blueprint `03-at5-blueprint.yaml` aceita identificadores determinísticos legíveis gerados no `inventory.json` local (ex.: `model: "brit-8000"`, `cab: "4x12-brit-v30"`, `mic: "dyn-57"`, `stomp: "overscream"`), com campo opcional `guid_override` apenas para casos sem nome. O compilador resolve `slug -> guid` e aplica formatação automática (ex.: remoção de hifens em `SpeakerModel0..3`).
2. **CLI em 3 Níveis de Contexto Controlado:**
   - `at5-forge inventory summary --json` (`< 500 B`): totais por categoria e contagem de licenciados vs. não verificados/demo.
   - `at5-forge inventory search --category amp --query "brit|800" --licensed-only --limit 15 --json` (`< 1.5 KB`): retorna apenas `slug`, `display_name`, `category`, `licensed`, `param_count` (sem dump de parâmetros).
   - `at5-forge inventory inspect <slug> --json`: retorna o esquema exato de parâmetros de **um único modelo** (`key`, `type`, `min`, `max`, `default`, `unit_hint`, `has_typo_alias`, `guid`, `category_role`).
3. **Validador Auto-Corretivo + Binding Explícito de Knobs de Calibração:**
   - Se o usuário/agente errar um nome de parâmetro (`PeakReduction` em vez de `PealReduction`, ou `Bass` em vez de `Bass_JCM800AT4`), `at5-forge validate --json` retorna sugestões exatas `did_you_mean` filtradas daquele `slug` e o comando exato `at5-forge inventory inspect <slug> --json`.
   - Em `calibration_targets`, os parâmetros controláveis precisam ser amarrados explicitamente pelos nomes canônicos do modelo alvo (`knob_bindings`: `gate_threshold_param`, `pre_drive_param`, `amp_gain_param`, `amp_bass_param`, `amp_mid_param`, `amp_treble_param`, `amp_presence_param`, `amp_master_param`, `post_eq_target_slot`), validados antes de iniciar o daemon.

### 5.3 Especificação Matemática do Motor DSP de Guitarra (`dsp/`) e da Suíte DI (`di-suite/`)

1. **Segmentos Obrigatórios da Suíte DI (`di-manifest.json`):**
   - `silence_pre` (`1.5 s`): mede piso quiescente real considerando hold+release do Noise Gate (`100–500 ms`) e detecta burst demo do Custom Shop.
   - `chug_isolated` (`3–4` batidas palm-mute **isoladas**, espaçadas por `700 ms` de silêncio): impede sobreposição de caudas graves em chugs corridos.
   - `chug_gallop` (semicolcheias alternadas rápidas): audita velocidade de tracking/abertura do Noise Gate sem comer o ataque.
   - `power_chord_sustain` (`2.0 s` tônica+5ª+8ª): núcleo da medição espectral estacionária, médios, presença e fizz.
   - `open_complex_chord` (ex.: `Em9`/`Cadd9` dedilhado + rasgado): expõe intermodulação e embolamento invisíveis em power chords de 2 notas.
   - `lead_sustain_decay` (`3.5 s` nota única sustentada caindo até `-40 dB`): mede fizz agudo, sustain e **guarda contra corte prematuro de gate**.
   - `dynamic_touch` (ataque leve `-12 dB` vs. ataque forte `0 dB`): mede taxa efetiva de compressão não-linear (`CR_eff`).
   - `tech_probes` (gerados sinteticamente): senoide `440 Hz` calibrada, dual-tone `440 + 550 Hz` (IMD) e Farina log sweep a `-42 dBFS` (resposta linear pura $|H_{\text{lin}}(f)|$ do conjunto cab+pós-EQ sem saturar o pré).

2. **Ancoragem de Ganho por Classe de Captador (Nunca Normalização RMS Global):**
   - A normalização pelo RMS do arquivo inteiro distorce arquivos com muito silêncio em até `+14 dB`. O loader aplica **um único ganho escalar global** calculado pelo **99º percentil do pico ativo** dentro do segmento `power_chord_sustain`:
     - `single_coil_vintage`: pico alvo `-12.0 dBFS`
     - `humbucker_paf`: pico alvo `-8.0 dBFS`
     - `humbucker_high_output`: pico alvo `-5.0 dBFS`
     - `active_emg`: pico alvo `-3.5 dBFS`
   - Para DIs externos (`--di <wav>`), o CLI reporta o trim exato sugerido em dB para manter o ganho real da cadeia sem mascarar o arquivo.

3. **Alinhamento, DC Guard e Métricas DSP Sem Falhas:**
   - **Pré-processamento obrigatório:** remoção de DC + HPF `10 Hz` (assimetria valvulada gera DC que vaza abaixo de `70 Hz`; checagem `dc_offset_dbfs < -45 dBFS`), compensação pela latência reportada pelo VST3 e **refinamento de onset por correlação cruzada (`±15 ms`)** contra o envelope do DI seco antes de recortar cada segmento.
   - **Normalização de Loudness Interna:** antes de calcular deltas espectrais entre renders ou contra `profile-ref`, igualar a sonoridade integrada ativa para que mudanças de volume master não disfarcem desvios de EQ/fizz.
   - **8 Bandas Contíguas Parseval (`20 Hz` a Nyquist — Zero Gaps):**
     1. `sub_rumble` (`20–70 Hz`, ajustado a `20–45 Hz` para afinações baixas de 7/8 cordas)
     2. `thump_fundamental` (`70–160 Hz`)
     3. `low_mid_mud` (`160–350 Hz`)
     4. `body_honk` (`350–800 Hz`)
     5. `mid_bark` (`800–2000 Hz`)
     6. `presence_bite` (`2000–5200 Hz`)
     7. `fizz_zone` (`5200–11000 Hz`)
     8. `ultrasonic_air` (`11000–20000 Hz`, limite rígido `<-32 dB` rel. total para detectar gabinete bypassado ou aliasing digital)
   - **Métrica Composta de Fizz e Aspereza (sem punir `4–5 kHz`):**
     - `fizz_to_bite_db`: $10 \log_{10}(E_{5.5\text{--}11\text{ kHz}} / E_{2.0\text{--}5.0\text{ kHz}})$, condicionado à classe do preset (`clean`, `crunch`, `high_gain`).
     - Picos narrowband tipo *ice-pick* / *comb-whistle* em `2.2–9.0 kHz` contra baseline suavizado em 1/3 de oitava (alerta se proeminência `> 6.0 dB`).
     - Piso ultrassônico `11–20 kHz`.
   - **Palm-Mute Tightness Travado na Afinação (`chug_isolated`):**
     - Banda dinâmica baseada no `tuning_root_hz` do manifesto: **`[0.85 * f0_root, 2.6 * f0_root]`** com filtro passa-banda **Bessel/Linkwitz-Riley causal de 2ª ordem** ($\tau_{\text{filtro}} < 6\text{ ms}$, eliminando ringing de Butterworth 4ª ordem e pré-ringing de `sosfiltfilt`).
     - Integração reversa de **Schroeder EDC** ($T_{15}$ de `-3` a `-18 dB`) na banda grave ($\tau_{\text{low}}$) e na banda média de palheta `800 Hz–4 kHz` ($\tau_{\text{mid}}$), substituindo Hilbert (que oscila em batimentos $|f_2-f_1|$). Reporta **Flub Ratio** ($\tau_{\text{low}} / \tau_{\text{mid}}$) e razão ataque/bloom $10\log_{10}(E_{[0,45\text{ ms}]} / E_{[80,250\text{ ms}]})$.
     - **Detector Anti-Goodhart Gate-Cliff:** falha dura se a envoltória cair `> 25 dB` em `15 ms` ou se $R^2_{\text{EDC}} < 0.85$ (impede o calibrador de fingir tightness esmagando o gate no meio do chug).
   - **Saturação Real (`tech_probes` + `dynamic_touch`):**
     - `THD` e razão **Par/Ímpar** $(\text{H2}+\text{H4})/(\text{H3}+\text{H5})$ compensadas pela curva linear do gabinete $|H_{\text{lin}}(f)|$ obtida no sweep Farina a `-42 dBFS`, mais **IMD dual-tone (`440 + 550 Hz`)** e compressão dinâmica real $\text{CR}_{\text{eff}} = \Delta\text{RMS}_{\text{in}} / \Delta\text{RMS}_{\text{out}}$.
   - **`profile-ref` para Stems de Disco:**
     - Mede correlação estéreo $\rho_{LR}$. Se $\rho_{LR} < 0.35$, sinaliza `double_tracked_detected: true` e usa a **média das potências espectrais independentes** $\frac{1}{2}(|S_L(f)|^2 + |S_R(f)|^2)$ em vez da soma mono (evita perda de `-3 dB` e comb filtering).
     - Compara envelopes suavizados em **1/2 oitava** acima de `200 Hz` com média subtraída (invariante a volume e a riffs/afinações diferentes), reportando alertas para provável vazamento de pratos (`> 6 kHz`) ou bumbo (`< 70 Hz`) de stems separados por IA. Saída marcada `advisory_only: true`.

### 5.4 Protocolo do Calibrador em Duas Passagens (`Dry-Core` -> `Wet-Rig`)
Para impedir acoplamento não-linear entre ganho, gate, LFO de modulação e cancelamento de fase VIR:
1. **Passagem Dry-Core (todos os módulos classificados como `time_mod_wet` — Reverb, Delay, Chorus, Phaser, Flanger — temporariamente bypassados, mantendo ganho unitário):**
   - **Stage 1A (Pre-Drive & Gain Structure):** Gate desligado e gabinete fixado temporariamente em posição de referência single-mic sem sala (`Mic1_Mute=1`, `Room_Mute=1`). Ajusta pre-OD/HPF e `amp_gain` até atingir metas de `CR_eff`, IMD e `chug_tightness_ratio`.
   - **Stage 1B (Bisseção Dual-Boundary do Noise Gate):** 4–5 iterações de bisseção 1D travando `gate_threshold` entre o teto de ruído em `silence_pre` e a restrição rígida de **zero corte em `lead_sustain_decay`** (sem degrau `> 12 dB` em janela de `20 ms` até `-30 dB` abaixo do pico) + perda `< 1.5 dB` no ataque fraco de `dynamic_touch`.
   - **Stage 1C (Jacobiano Acoplado do Tone-Stack):** Perturba parâmetros reais do amp (`Bass`, `Mid`, `Treble`, `Presence`, `Depth`) em $\pm 1.5$ unidades num clipe curto de `1.5 s` (`power_chord + chug`), monta a matriz jacobiana $\mathbf{J}$ sobre as 8 bandas e aplica passo limitado por regularização Ridge $\Delta\theta = (\mathbf{J}^T \mathbf{W}\mathbf{J} + \lambda \mathbf{I})^{-1}\mathbf{J}^T\mathbf{W}\mathbf{e}$ com rollback via `.forge-history/best.yaml`.
   - **Stage 2 (Busca VIR em Grade Grosso-Fina + EQ Pós-Cab Limitado):**
     - Busca global de **9–12 pontos em grade estruturada** sobre `(Mic0XAxis, Mic0YAxis, Mic0Distance)` + refinamento por pattern search com **passo mínimo de 2 quanta VIR (`>= 0.06`)** (jamais Secant cego sobre grade quantizada).
     - Se `Mic1` estiver ativo (`level > -40 dB`), co-otimiza inversão de polaridade (`Mic1Phase`) + alinhamento de distância e aplica **detector cepstral real** (picos em quefrencies `0.15–3.0 ms`) para barrar cancelamento comb severo.
     - Após travar o VIR, permite apenas EQ cirúrgico pós-cab dentro de orçamento estrito: no máximo 1 HPF (`60–110 Hz`), 1 LPF (`6.5–12 kHz`), 2–3 cortes narrowband (`Q >= 3.5`, teto `-5.0 dB`) e 1 trim largo (`±2.5 dB`).
2. **Passagem Wet-Rig (Stage 3 — Auditoria com FX Molhados Reativados):**
   - Reativa `time_mod_wet` e valida apenas métricas compatíveis: Direct-to-Reverberant Ratio (DRR), correlação mono ($\rho_{LR} \ge -0.15$), True Peak ($\le -1.0\text{ dBTP}$) para detectar saturação em feedback de delay, e espectro integrado de longo prazo (`>= 2.5 s`) caso o LFO não resete deterministicamente.
   - Executa gate final completo nos 8 segmentos do DI e gera `test-report.json`, `test-report.md` e `diagnostic-plots.png`.

---

## 6. Roadmap Completo de Execução (Fase 0 -> Milestones 0 a 4)

| Fase | Entregáveis Principais | Gates de Verificação e Critério de Saída |
| :--- | :--- | :--- |
| **Fase 0** *(Análise Empírica)* | Execução dos Probes 0.1–0.7 via scripts temporários; documentação completa com números reais e decisões de pivô em `docs/PHASE0-FINDINGS.md`. | **Todos os 7 Gates (0.1–0.7) aprovados** com logs reproduzíveis. Sem aprovação, não avançar ao Milestone 0/1. |
| **Milestone 0** *(Scaffold, CI & Codec)* | `git init`, `pyproject.toml`, layout modular `at5_forge/`, `.gitignore` blindado, `at5_forge/codec/` (`juce_b64.py`, `raw_state.py`, `xml_io.py`), construtores sintéticos em `tests/conftest.py` e `.github/workflows/ci.yml`. | `ruff check`, **`mypy at5_forge`**, testes unitários de round-trip `VC2!`/Base64/`ValueTree` cruzando 255B e `>65.535B` + nomes UTF-8 + teste de higiene IP/paths passando localmente e no CI (3 SOs × Py3.11/3.13). |
| **Milestone 1** *(Inventory, IR & Compiler)* | `inventory/` (`pak_reader.py` com `--no-pak` fallback, `corpus_miner.py`, `init_cmd.py`, `query.py` em 3 níveis), `ir/` (`blueprint.py` Pydantic v2, `targets.py`, `validator.py` com `did_you_mean`), `compiler/compile_at5p.py` (`Version="2"`), `templates/`. | Validação cruzada determinística contra inventário mock e real; verificação de esquiva de esquemas AT4 16-tag, remoção de hífen em speakers, checagem `Chain` × `Rigs`, `LargePedal`, `DI_Mute=1` e `authorized==true`. |
| **Milestone 2** *(Daemon Isolado, DI Suite & Motor DSP)* | `vst3/daemon.py`, `vst3/worker.py` (Job Object + `os._exit(0)` + convergence settle + canário demo-hiss), `vst3/db_sync.py`, `di-suite/di-manifest.json` + pack CC0-1.0 em GitHub Release, `dsp/` completo + `tests/fakes/mock_amp.py` e golden test `@pytest.mark.vst3`. | Daemon estável em `20+` recargas consecutivas sem `rms=0.0003` nem deadlock no shutdown; `mock_amp.py` cobrindo 100% do motor DSP no CI offline em `< 2 s`; canário detecta 100% dos modelos demo não licenciados. |
| **Milestone 3** *(Calibrador Dry-Core/Wet-Rig & `profile-ref`)* | `calibrate/` (`dry_core.py`, `vir_and_eq.py`, `wet_rig.py`, `runner.py` com `.forge-history/best.yaml` rollback), `dsp/profile_ref.py`, comando `at5-forge auto-test` e plots diagnósticos. | Calibrador converge tanto no `mock_amp.py` (CI) quanto em render real no `AmpliTube 5.vst3` para **2–3 presets CS Free** (ex.: Clean/Edge-of-Breakup, Classic Crunch, High-Gain Tight) com `hard_failures == 0` e rollback comprovado em perturbação adversa. |
| **Milestone 4** *(MCP, Skill, Presets & Release `v1.0.0`)* | `mcp/server.py` (`at5-forge-mcp` 6 tools), `AGENTS.md`, `CLAUDE.md`, `.claude/skills/at5-forge/SKILL.md`, `README.md` + `README.pt-BR.md` (foco músico/engenheiro + automação opcional), builds `.whl`/`.tar.gz`, teste de wheel limpo fora do repo executando `new-preset` + `validate`. | `ruff`, `mypy`, `pytest -m "not vst3"`, `twine check dist/*`, teste limpo de wheel fora da raiz em 3 SOs e verificação `--install` com `Presets.db` no AmpliTube 5 real. |

---

## 7. Matriz de Rastreabilidade da Auditoria Adversarial (27 Falhas Corrigidas no Plano)

| # | Origem | Falha / Caso de Borda Detectado | Onde Foi Resolvido no Plano |
| :-: | :--- | :--- | :--- |
| 1 | Codec/VST3 | Prefixo `<raw_len>.` e alfabeto LSB-first do `MemoryBlock::toBase64Encoding` | Seção 1.2 + Gate 0.1 + `codec/juce_b64.py` |
| 2 | Codec/VST3 | `varMarker_String` UTF-8 `+1` NUL, salto `writeCompressedInt` em 65.535B e 6 comprimentos acoplados | Seção 1.2 + Gate 0.1 + Milestone 0 fuzz tests |
| 3 | Codec/VST3 | Vazamento de `PresetPath` e `JUCEPrivateData Bypass`, mais `<Input>` sendo ganho linear e não roteamento | Seção 1.2 / 1.3 + Gate 0.1 + Gate 0.5 |
| 4 | Codec/VST3 | Race assíncrona VIR (`GUILoadComplete="0"`, `rms=0.0003`) + burst demo branco (`tail_pk=0.27462`) | Seção 1.2 + Gate 0.2 + Convergence settle & Canary |
| 5 | Codec/VST3 | Deadlock Windows `DllMain` Loader Lock no teardown Python (`>4m39s`) | Seção 1.2 + Gate 0.3 + Subprocesso Job Object + `os._exit(0)` |
| 6 | Codec/VST3 | Existência de 3 esquemas `.at5p` (AT4 16-tag vs AT5 v1 triplicado vs AT5 v2 limpo) + `Chain` / `LargePedal` | Seção 1.3 + Gate 0.4 + Compilador emite `Version="2"` |
| 7 | Codec/VST3 | ~80% dos Cabs/Mics/Stomps/Racks sem sufixo no XML + vírgulas finais em `GearInfo/*.json` + hifens de speakers | Seção 1.3 + Seção 3.2 (Trade-Off 1) + Gate 0.4 |
| 8 | Codec/VST3 | Bloqueio SQLite, duplicação por case/barra e IDs nulos em `Presets.db` no `--install` | Seção 1.3 + Gate 0.7 + `vst3/db_sync.py` |
| 9 | Guitar DSP | Falha física de DI sintético + invalidade de sweep em saturação + silêncio curto de `0.5 s` | Seção 3.2 (Trade-Off 2) + Seção 5.3 (8 segmentos) |
| 10 | Guitar DSP | Variância de `~14 dB` entre captadores e erro da normalização RMS em arquivos com silêncio | Seção 5.3.2 (Ancoragem 99º percentil por `pickup_class`) |
| 11 | Guitar DSP | Ringing de Butterworth 4ª ordem, batimentos do Hilbert, banda fixa `80-200 Hz` e trapaça de gate no chug | Seção 5.3.3 (Banda travada no `f0`, Bessel 2ª ordem, Schroeder EDC, Gate-Cliff) |
| 12 | Guitar DSP | Gaps espectrais (`80-100`, `180-250`, `1.5-2k`, `4.5-6k`), HFER `>4 kHz` punindo bite e flatness invertida | Seção 5.3.3 (8 bandas contíguas + Fizz-to-Bite + `2.2-9kHz` + `>11kHz`) |
| 13 | Guitar DSP | THD indefinida em acordes/cab e burla de Crest Factor por limiter | Seção 5.3.3 (THD/IMD de-cabbed via sweep `-42 dBFS` + `CR_eff` real) |
| 14 | Guitar DSP | Acoplamento Ganho↔Volume↔Bright-Cap↔Pre/Post EQ e Gate sufocando sustain no Stage 1 | Seção 5.4 (Passagem Dry-Core: Stage 1A / Bisseção 1B / Jacobiano 1C) |
| 15 | Guitar DSP | Grade discreta do VIR travando Secant + cancelamento comb dual-mic e band-aid de pós-EQ | Seção 1.3 + Gate 0.6 + Stage 2 (grid passo `>=0.06`, cepstrum comb, budget pós-EQ) |
| 16 | Guitar DSP | `profile-ref` comparando mono single-track vs stem masterizado double-tracked | Seção 5.3.3 ($\rho_{LR} < 0.35$, média L/R independente, LSD 1/2-oitava) |
| 17 | Guitar DSP | Reverb/Delay/Chorus destruindo piso/EDC e LFO não-determinístico entre renders | Gate 0.5 + Seção 5.4 (Bypass `time_mod_wet` no Dry-Core + auditoria Wet-Rig Stage 3) |
| 18 | Guitar DSP | Bleed de capacitores/delay no daemon, ceifamento por latência e DC offset assimétrico | Gate 0.5 + Seção 5.3.3 (Flush `0.5s`, latência+cross-corr `±15ms`, DC guard `10Hz`) |
| 19 | OSS/Legal | Risco legal de `.pak`/`.cry` e ruído branco demo em gear não licenciado do Custom Shop | Seção 3.1 (Hard Ban) + Trade-Off 1 + Canary em silêncio |
| 20 | OSS/Legal | IP/Copyright e bloat de WAVs no Git para a suíte DI de guitarra | Seção 3.2 (Trade-Off 2: Probes procedurais + Release CC0-1.0) |
| 21 | OSS/Legal | Paywall de Quickstart ao usar presets MAX para quem só tem AmpliTube 5 CS Free | Seção 3.2 (Trade-Off 3: Presets flagship 100% CS Free) |
| 22 | Harness | Alucinação de GUIDs e estouro de contexto (evitar `fx_catalog.py` de 64 KB do SD3) | Seção 5.2 (Slugs canônicos, CLI 3 níveis `<500B`/`<1.5KB`, `did_you_mean`, `knob_bindings`) |
| 23 | Harness | Esquema rígido vs. roteamento futuro em grafo no AT5 | Seção 3.2 (Trade-Off 4: `topology: "single_chain_v1"` + reset de slots omitidos) |
| 24 | TDD/CI | Testabilidade completa do codec, DSP e calibrador no CI sem VST3, presets de fábrica ou WAVs | Seção 5.1 + Seção 6 (`conftest.py` sintético + `mock_amp.py` + hygiene test) |
| 25 | TDD/CI | Lições do CI do SD3 (`--no-build-isolation`, `mypy` ignorado, wheel test só com `--help`) | Seção 2 + Seção 6 (`pip install .`, `mypy` obrigatório, `new-preset`+`validate` fora do repo) |
| 26 | Arquitetura | Módulos God planos + escopo v1 inflado (`TONEX`, `A/B/C`, `Custom IR`, `ToneNET`) | Seção 3.2 (Trade-Off 4) + Seção 5.1 (subpacotes `<=350 LOC`/arquivo) |
| 27 | Adoção | Abertura de README alienando músicos + falta de critério rígido de corte antes do Milestone 1 | Seção 2 + Seção 4 (7 Gates Go/No-Go obrigatórios pré-M1) |
