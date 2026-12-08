# Kernel TurboDecky GamerPc

English version: [README.en.md](README.en.md)

Kernel Linux otimizado para entusiastas que querem alto
desempenho em multimídia e jogos nas distribuições Debian, Ubuntu e derivados.
O repositório `Kernel-TurboDecky-GamerPc` acompanha a versão upstream mais
recente publicada pelo kernel.org, incluindo release candidates (RCs).

## Compatibilidade de hardware

O pacote publicado é destinado a:

- Debian, Ubuntu e derivados que usem `.deb`, `dpkg` e `apt`;
- desktops, computadores portáteis e workstations x86-64/amd64;
- CPUs Intel, AMD e demais famílias x86-64 habilitadas pela configuração
  upstream;
- máquinas com qualquer quantidade de núcleos e threads suportada pelo kernel
  upstream e pelos recursos disponíveis no sistema.

A configuração conserva os drivers upstream para gráficos Intel e AMD,
armazenamento SATA/NVMe, USB, Ethernet, Wi-Fi, Bluetooth, áudio HDA/USB,
câmeras UVC/V4L2 e sistemas de arquivos usados em Debian e Ubuntu. Hardware
específico ainda depende de o respectivo driver upstream estar disponível na
versão do Linux escolhida pelo workflow.

Arquiteturas ARM/ARM64, 32 bits e sistemas que não executem pacotes Debian
`amd64` não são alvos desta Release. O driver proprietário da NVIDIA não é
incluído; seu módulo DKMS precisa ser recompilado para o novo `uname -r`. Com
Secure Boot ativo, a imagem e os módulos personalizados precisam ser assinados
ou a verificação deve ser desativada.

## Benefícios esperados

- **Responsividade e jogos:** BORE e POC Selector favorecem tarefas
  interativas: BORE ajusta a prioridade CFS/EEVDF conforme o tempo de burst, e
  POC escolhe CPUs ociosas considerando a topologia de cache. Isso pode
  melhorar a latência percebida e a consistência do frame time sob carga.
- **Tarefas RT e espera:** BORE atua no caminho CFS/EEVDF e preserva a espera
  futex ao recalcular o deadline da tarefa. Ele não transforma o kernel em
  PREEMPT_RT nem altera as classes SCHED_FIFO/SCHED_RR.
- **Resposta de frequência:** REFLEX acelera a transição de ocioso para ativo,
  enquanto NAP escolhe estados de idle de forma adaptativa. Para o REFLEX
  continuar controlando a política de frequência, `intel_pstate=passive` e
  `amd_pstate=passive` são incorporados ao cmdline; o modo padrão do
  `amd-pstate` também fica em `CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=2`.
- **I/O e carregamento:** ADIOS ajusta deadlines e lotes conforme a latência
  do dispositivo, favorecendo operações síncronas durante acesso intenso a
  disco.
- **Latência de DMA na GPU integrada AMD:** em IOMMU AMD compatível, o PerfOpt é habilitado automaticamente para
  dispositivos elegíveis usando um domínio DMA identity; o caminho otimizado do
  IOMMU pode reduzir a latência de DMA. Esse caminho não configura ATS/PRI/PASID/SVA e altera
  o isolamento de DMA; o efeito depende do hardware e da carga, sem percentual garantido. Não há opção amdgpu.iommu_perfopt para desativá-lo em tempo de execução.
- **Memória:** CAST LRU reduz reclaim agressivo e thrashing; ZRAM-IR usa LZ4
  e ZSTD para manter mais páginas úteis sob pressão de memória.
- **Gerenciamento de VRAM:** o controlador `dmem` e o port TTM priorizam o
  despejo de buffers não protegidos e respeitam `dmem.low` e `dmem.min`. Em
  GPUs AMD sob pressão de VRAM, isso pode reduzir migrações indesejadas para
  GTT, travamentos curtos e variações de frame time.
- **Multimídia:** os drivers upstream de vídeo, áudio, câmera, armazenamento e
  rede permanecem disponíveis sem a poda que existia no perfil de uma única
  máquina.
- **Otimização de compilação:** Clang/LLVM, ThinLTO, Polly e O3 reduzem parte
  do custo de chamadas e loops do kernel sem usar `-march=native` do runner.

`mitigations=off` e `nowatchdog`; isso pode
reduzir latência, mas diminui proteções contra vulnerabilidades de CPU e
desativa watchdogs. Avalie esse trade-off antes de usar o kernel em uma
máquina exposta ou de produção.

## Política de versão e identidade

Fonte: [kernel.org](https://www.kernel.org/releases.json). A compilação diária
seleciona a versão upstream mais recente, inclusive RC. Uma RC é publicada
como pré-lançamento e não substitui a versão estável no instalador padrão.
O disparo manual também permite escolher o canal `stable`. Um patch
incompatível bloqueia o build até seu porte ser validado, sem baixar a revisão.
O build clona a tag `v<versão>` e confirma a versão pelo Makefile antes de
aplicar qualquer patch. A configuração-base é gerada pelo `x86_64_defconfig`
da própria árvore Linux-alvo e recebe as sobreposições versionadas em
`config/kernelnote.config`.


## Patchset de desempenho

- **BORE scheduler** — [firelzrd/bore-scheduler](https://github.com/firelzrd/bore-scheduler/tree/main/patches/testing): ajuste de prioridade CFS/EEVDF orientado pelo tempo de burst. O resolvedor prioriza a revisão upstream mais nova e registra commit, caminho, SHA-256 e tamanho. Na série estável Linux 7.3, a equivalência revisada entre o patch nativo 7.0.1 e a revisão 7.0.1r2 é autenticada pelos hashes das duas fontes, sem lista fixa de patchlevels; versões posteriores do BORE continuam tendo prioridade. BORE e `sched_ext` passam por `patch --fuzz=0 --dry-run` antes da aplicação, também com `--fuzz=0`. A adaptação `sched_ext` preserva a API `reweight_task_fair()` do Linux 7.3 e registra a relação entre fonte e porte no lock. Contextos incompatíveis impedem a aplicação; a compilação do kernel e dos módulos continua obrigatória antes da publicação.
- **POC Selector** — [firelzrd/poc-selector](https://github.com/firelzrd/poc-selector): seleção eficiente de CPU ociosa considerando LLC e topologia.
- **NAP CPUIdle** — [firelzrd/nap](https://github.com/firelzrd/nap): predição adaptativa do estado de idle.
- **REFLEX CPUFreq** — [firelzrd/reflex](https://github.com/firelzrd/reflex): resposta rápida idle→busy combinada com PELT.
- **Zen interativo** — a branch `zen-sauce` da série Linux compatível mais nova
  é resolvida automaticamente; os commits atuais de `evdev` e P-State que
  completam o perfil também ficam registrados no `patch-lock.json`.
- **CAST LRU** — [firelzrd/lru_cast](https://github.com/firelzrd/lru_cast): reclaim adaptativo para desktops.
- **ADIOS** — [firelzrd/adios](https://github.com/firelzrd/adios): scheduler de I/O adaptativo, embutido e padrão.
- **ZRAM-IR** — [firelzrd/zram-ir](https://github.com/firelzrd/zram-ir): LZ4
  primário e ZSTD como recompressor de prioridade `1`. O pacote
  `turbodecky-tuning` instala um *drop-in* para o `zram-generator` que substitui
  a política de compressor da distribuição antes de `zram0` receber `disksize`,
  preservando o tamanho e a prioridade de swap configurados pelo sistema. Um
  `ExecStartPre` de `systemd-zram-setup@` reforça a configuração antes da
  inicialização; o helper UDEV permanece apenas como contingência segura e
  nunca redefine swap ativo.
- **VRAM por cgroup / TTM** — suporte nativo da base upstream, habilitado por
  `CONFIG_CGROUP_DMEM=y`. O pacote de userspace `turbodecky-vram` é preservado;
  o patch agregado antigo não é baixado nem reaplicado.

O workflow resolve e registra Clear Linux, O3, workaround libbpf, otimizações
universais de CPU, DKMS-Clang, Polly, diagnósticos de firmware, três correções
minstrel_ht e o fix ath11k remapped CE. O revert ath11k DISABLE_KEY existente é
preservado. O fsync legado opcode 31 e os patches já upstream de C23/libbpf,
Bluetooth SSP e Qualcomm ath11k foram removidos da série.

## Gerenciamento de VRAM por cgroup

A integração de VRAM não aumenta a capacidade física da placa e não reserva
uma quantidade fixa de memória para todos os jogos. Ela fornece ao TTM e ao
controlador `dmem` informações de prioridade por cgroup para tomar decisões
melhores quando a VRAM está próxima do limite.

### O que muda

- a cobrança da memória do dispositivo é associada ao cgroup da aplicação;
- `dmem.low` fornece proteção de melhor esforço;
- `dmem.min` fornece proteção mais forte;
- buffers não protegidos são considerados primeiro para despejo;
- uma alocação protegida pode tentar recuperar VRAM antes de cair em um domínio
  mais lento, como GTT;
- a proteção entre cgroups irmãos considera o ancestral comum;
- o port para Linux 7.1 é aplicado por âncoras semânticas e não usa
  `patch --fuzz`.

O pacote `turbodecky-vram` acompanha a Release e instala:

- `dmemcg-booster` 0.1.2;
- `dmemcg-booster-system.service`;
- `dmemcg-booster-user.service`;
- delegação de cgroup com `Delegate=yes`;
- o lançador `turbodecky-vram-run`.

Os serviços de sistema e usuário são habilitados por padrão durante a
instalação. Um reinício após instalar a Release é recomendado para garantir que
o novo kernel, a delegação do serviço de usuário e os controladores de cgroup
estejam ativos.

### Ativação automática e manual

Depois de instalar todos os pacotes `.deb` da Release, verifique os serviços:

```bash
systemctl status dmemcg-booster-system.service
systemctl --user status dmemcg-booster-user.service
```

Caso estejam desativados, habilite-os manualmente:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dmemcg-booster-system.service

systemctl --user daemon-reload
systemctl --user enable --now dmemcg-booster-user.service
```

Confirme que o kernel expõe o controlador de memória de dispositivos:

```bash
cat /sys/fs/cgroup/cgroup.controllers
```

A saída deve conter `dmem`. Uma verificação direta pode ser feita com:

```bash
tr ' ' '\n' < /sys/fs/cgroup/cgroup.controllers | grep '^dmem$'
```

Se `dmem` não aparecer, confirme que o sistema iniciou com o kernel
TurboDecky:

```bash
uname -r
```

O resultado deve seguir o formato
`linux.<versão>.turbodecky`.

### Steam

Para colocar um jogo da Steam em um escopo systemd próprio, use nas opções de
inicialização:

```text
turbodecky-vram-run %command%
```

Com gamescope:

```text
turbodecky-vram-run gamescope -f -- %command%
```

Adicione ao gamescope as opções de resolução, taxa de atualização e upscaling
adequadas ao computador. Versões recentes do gamescope podem identificar o
jogo em primeiro plano e complementar a proteção do cgroup.

### Jogos fora da Steam

Execute o jogo ou launcher pelo wrapper:

```bash
turbodecky-vram-run /caminho/para/o/jogo
```

Também é possível envolver um launcher:

```bash
turbodecky-vram-run heroic
turbodecky-vram-run lutris
```

O wrapper cria um escopo systemd separado. Para que a proteção seja ajustada
dinamicamente conforme a janela em primeiro plano, use uma integração
compatível do compositor ou launcher.

### KDE Plasma

No Plasma, `plasma-foreground-booster-dmemcg` pode complementar o
`dmemcg-booster` e atualizar a proteção conforme a janela ativa. Ele é
opcional e não é instalado pelo pacote genérico, porque adicionaria
dependências do Plasma e Qt a sistemas Cinnamon, GNOME e outros desktops.

### Compatibilidade e limitações

O benefício principal é esperado em GPUs AMD que usam AMDGPU e TTM,
especialmente modelos com 4 a 8 GiB de VRAM e jogos que ultrapassam ou se
aproximam do limite disponível.

- em uma GPU Intel sem TTM/AMDGPU, não há benefício direto da política de
  despejo de VRAM;
- o driver proprietário da NVIDIA não usa esta integração;
- quando existe VRAM livre, a diferença pode ser nula;
- a otimização procura reduzir stutter e decisões ruins de despejo, não garantir
  aumento de FPS médio;
- lançar o jogo em um escopo separado não substitui uma integração real de
  detecção da aplicação em primeiro plano.

Detalhes técnicos, procedência dos patches e informações de validação estão em
[VRAM.md](VRAM.md).

## Instalação automática da última Release

A última Release pode ser instalada pelo script versionado em
[`scripts/install-latest-release.sh`](scripts/install-latest-release.sh):

```bash
curl -fsSL \
  "https://raw.githubusercontent.com/zarpon/Kernel-TurboDecky-GamerPc/main/scripts/install-latest-release.sh" \
  | sh
```

O script consulta `/releases/latest` e prefere o asset
`turbodecky-linux-*.zip`. Se a Release não tiver nenhum ZIP, ele baixa todos os
assets `.deb`, incluindo `turbodecky-vram`. Em ambos os modos, valida os
pacotes e a arquitetura, normaliza permissões, calcula a ordem de instalação
pelas dependências declaradas, usa `dpkg`, corrige dependências externas com
`apt-get -f install` e atualiza o GRUB.

Após a instalação, reinicie o computador e confirme o kernel com `uname -r`.
As instruções completas estão em [INSTALL.md](INSTALL.md).

## Perfil de compilação e swap

O kernel usa O3. A instalação ativa LZ4 zswap com limite de pool de 40%,
shrinker ativo e swapfile de 150% da RAM na partição de `/home`. ZRAM e
os serviços que o ativam são desativados persistentemente. Consulte
[SWAP.md](SWAP.md) para comportamento, requisitos e verificação.

O tuning usa `vm.vfs_cache_pressure=100`, `vm.dirty_background_ratio=2` e
`vm.dirty_ratio=5`. Os defaults próprios do LRU CAST são preservados.

## Ferramentas NAP

Cada build busca as ferramentas mais recentes na branch `main` do NAP e
registra o commit e os hashes usados no pacote.

A instalação preserva automaticamente o aprendizado do NAP entre boots e salva
os pesos a cada 30 minutos. Inclui `napctl` e o visualizador offline
`/usr/share/nap/napviz.html`, gerado com o modelo do kernel compilado. Consulte
[NAP-TOOLS.md](NAP-TOOLS.md) para compatibilidade, comandos e verificação.
