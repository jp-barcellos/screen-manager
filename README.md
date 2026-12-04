# Screen Manager

Programa gratuito para Windows que divide a tela em regiões. Foi feito para quem usa monitor ultrawide. Com ele você pode:

- compartilhar só uma parte da tela no Google Meet;
- encaixar janelas em zonas, arrastando com Shift ou pelo teclado;
- manter uma janela sempre no topo.

## Instalar

Precisa do Windows 11 ou do Windows 10 versão 2004 ou mais nova.

1. Instale o Python: [baixar o instalador oficial](https://www.python.org/ftp/python/3.13.15/python-3.13.15-amd64.exe). Pode aceitar as opções padrão. O Python da Microsoft Store não serve.
2. Baixe o programa: [screen_manager.pyw](https://github.com/jp-barcellos/screen-manager/releases/latest/download/screen_manager.pyw).
3. Dê dois cliques no arquivo baixado e responda às perguntas. Uma delas é se ele deve abrir junto com o Windows.

O programa fica na bandeja, perto do relógio. O ícone pode estar escondido na setinha `^`.

## Começar a usar

1. Aperte **Ctrl+Alt+R** e arraste o mouse para criar uma região. Ou aperte **F1** a **F5** para usar um layout pronto.
2. Aperte **Enter** para compartilhar a região verde.
3. No Meet, vá em **Apresentar agora > Janela > Screen Manager**.

O manual completo está no programa: clique com o botão direito no ícone da bandeja e escolha **Manual de instruções**.

## Atualizações e privacidade

O programa procura versões novas nesta página do GitHub e se atualiza sozinho quando não está em uso. Ele não envia seus dados nem a imagem da sua tela para lugar nenhum. Suas regiões, layouts e atalhos ficam no seu computador, em `%APPDATA%\ScreenManager`.

## Remover

Vá em **Configurações do Windows > Aplicativos** e remova **Screen Manager**.

## Para quem mexe no código

Com a pasta clonada pelo Git, abrir o `screen_manager.pyw` roda o programa direto, sem instalar. Para publicar uma atualização, aumente `VERSAO` no começo do arquivo e envie para a branch `main`. O GitHub publica a versão nova automaticamente.
