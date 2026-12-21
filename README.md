# Video Cropper 4:1

Aplicativo desktop em Python para recortar vídeos em proporção fixa **4:1** e exportar no tamanho final de **2688x672**.

## Features

- **Interface gráfica (Tkinter)** para seleção visual do recorte.
- **Recorte interativo com proporção fixa 4:1**, arrastando o mouse sobre o frame do vídeo.
- **Preview de um frame do vídeo** para definir a área de corte com precisão.
- **Processamento em lote**: lê automaticamente os vídeos da pasta `./videos`.
- **Exibe apenas vídeos pendentes** na tela principal (os já processados ficam no log).
- **Fila de exportação em segundo plano** (thread worker), permitindo selecionar o próximo vídeo enquanto os anteriores são salvos.
- **Log persistente de processamentos** (`./videos/output/process_log.json`) com nome do arquivo, valores de recorte, resolução de referência, saída e data/hora.
- **Navegação do log na tela principal** com botões **◀ Voltar / Próximo ▶**, exibindo o frame do vídeo e o retângulo de recorte salvo.
- **Reprocessamento individual** do vídeo do log (botão na tela principal / menu).
- **Remoção de item do log** para marcar um vídeo como pendente novamente.
- **Compatibilidade com MoviePy 1.x e 2.x**.
- **Escala proporcional das coordenadas** quando o vídeo processado tem resolução diferente da usada no preview.
- **Exportação em MP4** (`libx264`/`aac`) para `./videos/output/`.
- **Opção de pular vídeos** que não precisam de recorte.
- **Formatos de entrada suportados**: `.mp4`, `.avi`, `.mov`, `.mkv`, `.webm`, `.m4v`.

## Requisitos

- Python 3.9+
- Tkinter (geralmente incluído no Python; em algumas distros Linux pode exigir pacote do sistema, como `python3-tk`)
- Dependências Python: `moviepy`, `pillow`, `numpy`

## Instalação

```bash
pip install -e .
```

## Uso

1. Coloque os vídeos na pasta `./videos` (na raiz do projeto / diretório de execução).
2. Execute o aplicativo:

```bash
video-cropper
```

Ou diretamente:

```bash
python src/main.py
```

3. Arraste no preview para definir a área de recorte (4:1).
4. Clique em **"Enfileirar corte e próximo"** para salvar na fila e avançar.
5. Os arquivos recortados serão gerados em `./videos/output/` com o sufixo `_2688x672.mp4`.
