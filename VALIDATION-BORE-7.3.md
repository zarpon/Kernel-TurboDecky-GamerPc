# BORE: atualizações estáveis da série Linux 7.3

## Defeito e correção

O build #776, execução `46430423003`, parou antes de compilar o Linux
7.3.7. A equivalência revisada entre o BORE nativo 7.3 e a revisão upstream
7.0.1r2 estava limitada aos alvos 7.3.3–7.3.6 em três verificações.
Fora dessa lista, o resolvedor escolhia a variante 7.2r2 e o finalizador
recusava corretamente um patch de outra série.

A equivalência pertence às duas fontes autenticadas, e não a um número de
patchlevel do Linux. O resolvedor e o validador agora aplicam a mesma regra
à série **7.3 estável**, incluindo `7.3` e `7.3.N`. RCs e outras séries não
recebem essa exceção. Os hashes das duas fontes, seus caminhos e o commit
upstream continuam obrigatórios. Revisões realmente posteriores do BORE
continuam tendo prioridade.

O histórico upstream `8e1b3d4081e4667513bed5888534295f79d89add` mostra que
7.0.1r2 remove somente as seções `localversion` e `scripts/setlocalversion`
do patch 7.2; nenhuma seção comum de código mudou. O patch nativo 7.3 já
exclui esses arquivos. A regra não autoriza substituir uma revisão nova
por uma antiga quando seu código muda.

BORE e a correção `sched_ext` agora usam explicitamente `--fuzz=0` tanto
no dry-run quanto na aplicação. O padrão do GNU patch aceita fuzz; omitir
a opção não era suficiente para garantir a preservação do contexto.
O finalizador mantém a exigência de série compatível, a autenticação do
lock e a adaptação `reweight_task_fair()` já revisada para Linux 7.3.

## Fontes verificadas

| Componente | Identificação |
|---|---|
| Linux | `gregkh/linux`, `v7.3.7`, commit `c75c928bb4af01748aa107d9fb254e7ac79c49a9` |
| BORE upstream | `firelzrd/bore-scheduler`, commit `575c13bd2d8a0d96a2d445a87d5a71d20890b631` |
| BORE nativo | `patches/testing/0001-linux7.3-rc2-bore-7.0.1.patch` |
| SHA256 nativo | `59349771e5cde001b5456b29b9d302f5dca9cdbe60beb43d1161a85b21c1a82d` |
| SHA256 da revisão 7.2r2 | `2139a85722763041400ed609c27e598e4242cfe11342fe9b983d79fc515dc91d` |
| SHA256 do BORE preparado para 7.3.7 | `d096c4075e9a2ae37cefb1c79e95c1d7c72382f5898b5f6fcf5a4ea92b7b39eb` |
| SHA256 do `sched_ext` upstream | `cdf138cdb94fcb4e2988bd7d2873a51522fdb7212ec314fde202facaf8210b5c` |
| SHA256 do `sched_ext` preparado | `53f19fc63f7fa46ff7a4f8f95a884dce377e692380654c46aaa35b090a9c0824` |

O BORE principal aplica integralmente no 7.3.7. Seu porte altera somente
o Subject para registrar o alvo; não houve alteração funcional adicional.

## Compatibilidade com CAST no mesmo build

A preparação do CAST também tinha uma restrição literal a 7.3.6. A
preparação original foi executada contra 7.3.7 e recusou os contextos de
`mm/filemap.c` e `mm/rmap.c`. O adaptador existente é agora reutilizado
somente quando o alvo é estável 7.3, a versão real do Makefile corresponde
ao alvo, o hash upstream é o revisado e ambas as pré-imagens são exatas.
A aplicação integral por `git apply --check` continua obrigatória.

O patch CAST preparado em 7.3.7 tem SHA256
`bc572e0df33e03052bcf2b30c2188af208eba8f2a91932af01931dfbce9b95f3`,
idêntico ao porte usado no build #775 de 7.3.6. A chamada
`lru_cast_reparent()` permanece dentro de `lru_reparent_memcg()`, antes
de `for_each_lru()`. BORE e `sched_ext` também foram aplicados com fuzz
zero depois do CAST, na mesma árvore 7.3.7.

## Compilação local

Fonte Linux 7.3.7, `x86_64_defconfig` mesclado à configuração do TurboDecky,
Clang/LLD 19.1.7, `CONFIG_SCHED_BORE=y`, `CONFIG_LTO_CLANG_FULL=y` e
`CONFIG_WERROR=y`:

- Scheduler completo: `core`, `fair`, `build_policy`, `build_utility` e `bore`.
- Integração: `kernel/fork.o`, `kernel/exit.o` e `kernel/futex/waitwake.o`.
- Cobertura adicional com `CONFIG_SCHED_CLASS_EXT=y`, `CONFIG_BPF_SYSCALL=y`
  e `CONFIG_DEBUG_INFO_BTF=y`.
- Ambos os conjuntos compilaram sem erros e passaram pela ligação
  relocável com Full LTO. Os símbolos `reweight_task` e `reweight_task_fair`
  estão definidos no objeto ligado da configuração com `sched_ext`.

A primeira invocação usou o alvo explícito `kernel/sched/built-in.a` e
gerou dois avisos de receita duplicada do Kbuild, sem diagnóstico do
compilador. A cobertura adicional usou o alvo de diretório
`kernel/sched/` e terminou sem avisos. Essa validação é dos objetos
afetados e de sua ligação relocável; não representa boot nem link completo
de `vmlinux`. O workflow da PR fornece a validação integral do patchset,
da imagem e dos módulos com Clang 18.

## Regressões da automação

`scripts/validate-dynamic-patches-local.sh` passou: 205 execuções de testes
Python, sendo uma ignorada pelo teste de ambiente, além das verificações
shell. A cobertura inclui:

- Resolução usando um repositório Git temporário real, sem rede, para
  selecionar o BORE nativo equivalente e preservar a prioridade de r3/7.0.2.
- Alvos 7.3, 7.3.0, 7.3.7, 7.3.10 e 7.3.99, além dos patchlevels anteriores.
- Rejeição de hashes, caminhos, commits e proveniência adulterados.
- Exclusão de RCs e outras séries; uma fonte 7.2 continua sendo recusada
  mesmo se sua seleção for indevidamente marcada como exata.
- Finalização dos portes BORE e `sched_ext` preservando todos os hunks.
- Execução das funções shell reais contra um contexto que o GNU patch
  padrão aceita com fuzz: o build corrigido recusa antes de alterar a fonte.
- CAST: identidade real do kernel, fonte autenticada, pré-imagens exatas,
  preservação de `pte_present()` e do hook de reparenting.

A remoção da lista fixa evita a repetição desse bloqueio por simples
incremento do patchlevel. Mudanças reais de API ou de fonte ainda exigem
um porte compatível e uma compilação bem-sucedida.
