# Instalação da última Release

O instalador padrão seleciona o kernel mais novo publicado, incluindo RCs. Uma versão final tem prioridade sobre as RCs da mesma série. Para consultar a seleção sem instalar, use `sh install-latest-release.sh --print-release`. O instalador não remove os kernels anteriores.


O script consulta todas as páginas de releases, sem depender do rótulo
`Latest` do GitHub. Rascunhos e releases sem o ZIP oficial não são elegíveis.
Se a consulta falhar, nada é instalado. O script confere os pacotes, verifica
os checksums quando fornecidos, instala com APT e atualiza o GRUB.

## Comando rápido

O repositório público é `zarpon/Kernel-TurboDecky-GamerPc` e o token não é
necessário:

```bash
curl -fsSL \
  "https://raw.githubusercontent.com/zarpon/Kernel-TurboDecky-GamerPc/main/scripts/install-latest-release.sh" \
  | sh
```

O instalador aceita somente sistemas Debian/Ubuntu `amd64` e não impõe limite
de CPUs. Ele usa `sudo` quando não é executado como root. Para revisar o
script antes de executá-lo:

```bash
curl -fL \
  "https://raw.githubusercontent.com/zarpon/Kernel-TurboDecky-GamerPc/main/scripts/install-latest-release.sh" \
  -o install-turbodecky.sh
less install-turbodecky.sh
sh install-turbodecky.sh
```

## Fork privado

Para um fork privado, exporte um token do GitHub com permissão de leitura do
conteúdo:

```bash
export GITHUB_TOKEN='SEU_TOKEN_COM_LEITURA_DO_REPOSITORIO'
export TURBODECKY_REPOSITORY='seu-usuario/Kernel-TurboDecky-GamerPc'
curl -fsSL \
  -H "Authorization: Bearer ${GITHUB_TOKEN}" \
  -H "Accept: application/vnd.github.raw+json" \
  "https://raw.githubusercontent.com/zarpon/Kernel-TurboDecky-GamerPc/main/scripts/install-latest-release.sh" \
  | sh
```

`GH_TOKEN` também é aceito. O token é usado para consultar a API e baixar os
assets da Release pela API do GitHub.

## Após instalar

Mantenha o kernel anterior no menu do GRUB, reinicie e confirme o kernel em
execução:

```bash
uname -r
dpkg -l 'linux-*turbodecky*'
```

O pacote `turbodecky-tuning` pode aplicar políticas de sysctl, zswap, swapfile, THP e
GRUB. Em particular, `mitigations=off nowatchdog` favorece desempenho, mas
reduz proteções de segurança e desativa o watchdog do kernel. Revise essa
política antes de usar o kernel em máquinas expostas ou de produção.

## Zswap e swapfile após a instalação

O pacote configura LZ4 zswap com pool de 40% e cria um swapfile de 150% da RAM na partição
que contém `/home`. ZRAM e seus serviços são desativados persistentemente.
Consulte [SWAP.md](SWAP.md) para requisitos, tratamento de falhas e
verificação após reiniciar.
