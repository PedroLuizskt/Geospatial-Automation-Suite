# Geospatial Automation Suite

[![CI](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/actions/workflows/ci.yml/badge.svg)](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-3776AB)](pyproject.toml)
[![Licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green)](LICENSE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)

Caracterização geoespacial automatizada de unidades territoriais brasileiras (regiões, estados, municípios e imóveis rurais do CAR): mapas, quadros de áreas e dossiês técnicos em PDF construídos a partir de APIs públicas e do Google Earth Engine.

[Read in English](README.md)

> **Situação: reconstrução da v2 em andamento.** Os scripts originais (v1, escritos durante o estágio) estão sendo reconstruídos como um pacote Python instalável, tipado e testado, o `geosuite`. O código da v1 está congelado em [`legacy/`](legacy/) e os relatórios de exemplo estão anexados à [release v1.0.0](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/releases/tag/v1.0.0). O progresso é acompanhado fase a fase no roadmap abaixo.

## Por que uma v2

Os scripts da v1 provaram a ideia, transformando dias de trabalho manual de SIG em minutos, mas cada análise era um script isolado que dependia de arquivos baixados à mão e de caminhos locais fixos no código. A v2 mantém os mesmos produtos e muda a forma de construí-los:

- **Acesso a dados API-first.** As APIs de Localidades e Malhas do IBGE, os geoserviços do IBGE e da ANA, o SICAR e as coleções do Earth Engine substituem os downloads manuais, com cache local opcional.
- **Arquitetura limpa.** Modelo de domínio tipado (regiões, estados, municípios, imóveis rurais e áreas de interesse livres), análises que dependem apenas de interfaces e adaptadores de dados nas bordas.
- **Áreas corretas.** As áreas são calculadas em projeção equivalente (SIRGAS 2000 / Brazil Albers) ou com `ee.Image.pixelArea()` no Earth Engine, nunca a partir do tamanho nominal do pixel.
- **Gates de qualidade.** Ruff, mypy em modo estrito, pytest com mocks do Earth Engine e GitHub Actions em Linux e Windows.

## Roadmap

| Fase | Escopo | Situação |
| --- | --- | --- |
| 0 | Auditoria da v1 e roadmap | Concluída |
| 1 | Fundação do repositório: empacotamento, ferramentas e CI | Concluída |
| 2 | Modelo de domínio e núcleo puro (CRS, áreas, regras de Reserva Legal) | Concluída |
| 3 | Unidades territoriais pelas APIs do IBGE | Concluída |
| 4 | Layout cartográfico reutilizável | Concluída |
| 5 | Gateway do Earth Engine e uso do solo do MapBiomas | Concluída |
| 6 | Demais análises no Earth Engine | Planejada |
| 7 | Análises vetoriais via WFS do IBGE e serviços da ANA | Planejada |
| 8 | Dossiês de imóvel e municipal do CAR (SICAR) | Planejada |
| 9 | Orquestração, dossiê integrado e CLI final | Planejada |
| 10 | Site de documentação e release v2.0.0 | Planejada |

## Galeria (saídas da v1)

<table>
  <tr>
    <td width="50%"><img src="docs/assets/gallery/legacy_land_cover_mg_1985.png" alt="Uso e cobertura do solo de um imóvel rural em Minas Gerais em 1985, a partir do MapBiomas."></td>
    <td width="50%"><img src="docs/assets/gallery/legacy_land_cover_mg_2024.png" alt="Uso e cobertura do solo do mesmo imóvel rural em Minas Gerais em 2024, a partir do MapBiomas."></td>
  </tr>
  <tr>
    <td>Uso e cobertura do solo, 1985 (MapBiomas)</td>
    <td>Uso e cobertura do solo, 2024 (MapBiomas)</td>
  </tr>
  <tr>
    <td><img src="docs/assets/gallery/legacy_car_property_sc.png" alt="Imóvel rural do CAR em Santa Catarina com vegetação nativa, uso consolidado, áreas de preservação permanente e Reserva Legal."></td>
    <td><img src="docs/assets/gallery/legacy_soil_carbon_mt.png" alt="Mediana do estoque de carbono orgânico do solo entre 1985 e 2023 para um imóvel rural em Mato Grosso, a partir do MapBiomas Solo."></td>
  </tr>
  <tr>
    <td>Caracterização de imóvel do CAR (APP, Reserva Legal, uso consolidado)</td>
    <td>Carbono orgânico do solo, 0-30 cm (MapBiomas Solo)</td>
  </tr>
  <tr>
    <td><img src="docs/assets/gallery/legacy_ndvi_mt.png" alt="Mediana do NDVI em setembro de 2024 sobre um imóvel rural em Mato Grosso, a partir do Landsat 9."></td>
    <td><img src="docs/assets/gallery/legacy_slope_mt.png" alt="Mapa de declividade de um imóvel rural em Mato Grosso, derivado do NASADEM."></td>
  </tr>
  <tr>
    <td>NDVI, mediana de setembro de 2024 (Landsat 9)</td>
    <td>Declividade (NASADEM)</td>
  </tr>
</table>

Os relatórios completos em PDF estão anexados à [release v1.0.0](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/releases/tag/v1.0.0).

## Desenvolvimento (v2)

Requer Python 3.12 ou mais recente.

```bash
git clone https://github.com/PedroLuizskt/Geospatial-Automation-Suite.git
cd Geospatial-Automation-Suite
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pre-commit install
nox                                # lint, checagem de tipos e testes
geosuite --version
```

O cliente do Earth Engine é instalado com `python -m pip install -e ".[dev,ee]"`. O script `python scripts/check_endpoints.py` faz um smoke test dos serviços externos que os adaptadores de dados vão usar. Convenções e gates de qualidade estão em [CONTRIBUTING.md](CONTRIBUTING.md).

## Limites oficiais do IBGE

O comando `geosuite aoi` transforma um nome ou código no limite oficial, lido das APIs do IBGE (Localidades e Malhas v3) em vez de shapefiles guardados no disco:

```bash
geosuite aoi municipio "Juiz de Fora" --uf MG -o jf.gpkg   # resumo + GeoPackage
geosuite aoi municipio "Bom Jesus"          # homônimo em 5 UFs: lista todas, código de saída 66
geosuite aoi municipio 3136702 --offline    # código IBGE, só o cache local
geosuite aoi estado MG -o mg.geojson
geosuite aoi regiao Sudeste
geosuite aoi amazonia-legal -o amazonia_legal.gpkg   # LC 124/2007: 8 estados + Maranhão a oeste de 44°W
```

- Os nomes casam sem depender de acentos, maiúsculas, hífens e apóstrofos ("olhos d agua" encontra Olhos-d'Água/MG); um erro de digitação recebe sugestões.
- Todo download passa por um cache em disco com validade configurável; `--refresh` baixa de novo e `--offline` nunca acessa a rede.
- Falhas transitórias (timeout, HTTP 429/5xx) são repetidas com espera exponencial; a falha final vira uma linha `[ERRO]` com código de saída no padrão `sysexits`.
- Saídas: `.gpkg`, `.geojson`, `.fgb` ou `.shp`, em SIRGAS 2000 (EPSG:4674), com a área geodésica e a citação da fonte na tabela de atributos; `.kml` e `.kmz` (longitude/latitude, WGS 84) para o Google Earth.
- Os comandos também têm nomes em inglês: `municipality`, `state`, `region`, `legal-amazon`.

## Mapas de localização

O comando `geosuite relatorio localizacao` desenha o mapa de localização de qualquer uma dessas unidades, no layout dos mapas da v1 feitos para os termos de referência do IEF-MG:

```bash
geosuite relatorio localizacao municipio "Juiz de Fora" --uf MG       # outputs/mg-3136702-juiz-de-fora_localizacao.pdf + .png + .json
geosuite relatorio localizacao estado PA --paper ief-tr --kmz         # folha de 24 x 17 pol., mais o limite em KMZ
geosuite relatorio localizacao regiao Sudeste --basemap osm --lang en
geosuite relatorio localizacao amazonia-legal --basemap none -o amazonia.pdf
```

- **Medido, não suposto.** O mapa é desenhado em um CRS métrico (UTM, ou SIRGAS 2000 / Brazil Albers para áreas grandes) e mantém o tamanho exato do papel, de modo que a escala impressa (`1:N`) é a largura no terreno dividida pela largura impressa do quadro. A barra de escala é medida no elipsoide, no centro do mapa, e a seta aponta para o norte verdadeiro, girada pela convergência meridiana.
- **Folha.** Mapa de fundo Esri World Imagery ou OpenStreetMap (tiles em zoom escolhido pela resolução de impressão, com cache em disco; se o servidor de tiles estiver fora do ar, o mapa sai sem fundo e com um `[AVISO]`), grade de coordenadas em graus, minutos e segundos, mapas de situação (Brasil e, para um município, o estado), quadro de estatísticas, legenda e carimbo técnico que cita todas as fontes.
- **Estatísticas.** Área e perímetro geodésicos no GRS80, centroide ponderado pela área, extensão e fração dentro da Amazônia Legal; os mesmos números vão para o JSON gravado ao lado do PDF.
- **Papel e idioma.** `--paper a4|a3|a2|a1|ief-tr` (A3 por padrão; as fontes acompanham a folha) e `--lang pt|en`. PDF em 300 dpi com texto editável e PNG em 200 dpi.
- **Carimbo.** Responsável e instituição vêm de `GEOSUITE_AUTHOR` e `GEOSUITE_ORGANIZATION` e ficam de fora quando não definidos.
- Os comandos também têm nomes em inglês: `geosuite report location municipality|state|region|legal-amazon`.

## Uso e cobertura da terra (MapBiomas)

O comando `geosuite relatorio uso-solo` mede o uso e a cobertura da terra de qualquer unidade, em qualquer conjunto de anos da Coleção 11 do MapBiomas Brasil (1985-2025, 30 m), no Google Earth Engine, e desenha um mapa por ano e um resumo multitemporal:

```bash
earthengine authenticate                                               # uma vez por máquina
geosuite relatorio uso-solo municipio "Juiz de Fora" --uf MG          # 1985, 1995, 2005, 2015, 2025 + resumo
geosuite relatorio uso-solo estado MG --paper a2                      # o mesmo para o estado inteiro
geosuite relatorio uso-solo municipio 3136702 --years 2000-2025:5 --no-maps --lang en
geosuite relatorio uso-solo regiao Norte --years last --basemap none
```

- **Dados versionados.** Um catálogo fixa cada edição ao seu asset no Earth Engine, às bandas, à legenda (33 classes, com os nomes e as cores oficiais) e à licença (CC BY 4.0). O carimbo, o JSON e o CSV citam a edição, de modo que todo número pode ser rastreado até a coleção de origem.
- **Áreas reais, no servidor.** O `ee.Image.pixelArea()` é somado por classe com `ee.Reducer.sum().group()` na projeção nativa da imagem, e cada pixel conta com a sua área no elipsoide. O script da v1 multiplicava a contagem de pixels por 0,09 ha fixos, cerca de 6% a mais em Minas Gerais. As mudanças entre o primeiro e o último ano saem da mesma redução sobre `de * 1000 + para`.
- **Estados inteiros.** Unidades grandes são cortadas por uma grade em partes de até 60 milhões de pixels e em lotes de anos; uma requisição abandonada pelo Earth Engine é repetida com metade dos anos e, depois, em quartos. Toda requisição fica em cache no disco e não expira (uma edição não muda), então uma execução interrompida continua de onde parou e `--offline` redesenha um relatório sem credenciais.
- **Páginas.** Um mapa por ano: a imagem classificada é pedida na resolução de impressão, na grade do quadro do mapa (`ee.data.computePixels`), desenhada sobre o mapa de fundo, com as classes e suas áreas, a participação das classes de nível 1, a vegetação nativa e a área alterada desde o primeiro ano. A página de resumo traz a participação das classes de nível 1 em cada ano, a variação líquida por classe, a área das maiores classes, as principais transições e notas sobre como as áreas foram medidas.
- **Arquivos.** PDF com todas as páginas (300 dpi), um PNG por página, JSON com as áreas e as transições e CSV com os hectares de cada classe em cada ano. O PDF guarda uma só vez o mapa de fundo que se repete em todas as páginas, e as fotos em JPEG (a imagem classificada continua sem perdas); assim, um relatório de cinco anos de um estado inteiro tem cerca de 5 MB em vez de 78 MB.
- **Credenciais.** `GEOSUITE_EE_PROJECT` (ambiente ou `.env`) indica o projeto do Google Cloud registrado no Earth Engine, e a sessão usa as credenciais salvas pelo `earthengine authenticate`. Em servidores e na CI, `GEOSUITE_EE_SERVICE_ACCOUNT_KEY` aponta para a chave JSON de uma conta de serviço.
- **Paridade com o MapBiomas.** O `scripts/record_mapbiomas_fixtures.py` grava as estatísticas oficiais de Juiz de Fora e de Minas Gerais e as mesmas áreas medidas pelo `geosuite`; os testes em `tests/parity` verificam que elas concordam dentro de 3% por classe (ou 0,1% da unidade, para classes pequenas).
- Os comandos também têm nomes em inglês: `geosuite report land-cover municipality|state|region|legal-amazon`.

Dados do MapBiomas: Projeto MapBiomas, Coleção 11 da Série Anual de Mapas de Cobertura e Uso da Terra do Brasil, [brasil.mapbiomas.org](https://brasil.mapbiomas.org), CC BY 4.0.

## Modelo de domínio (prévia)

A Fase 2 adiciona o domínio tipado e o núcleo geométrico e legal puro. As áreas são medidas no elipsoide GRS80, nunca em Web Mercator:

```python
from shapely.geometry import box

from geosuite.core.forest_code import ReserveZone, Typology, legal_reserve_requirement
from geosuite.domain import AOI, UF, Municipality

aoi = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.60, -21.90, -43.20, -21.60),
)
aoi.label  # 'Juiz de Fora/MG'
aoi.metric_crs()  # <Projected CRS: EPSG:31983> SIRGAS 2000 / UTM zone 23S
aoi.area_ha()  # área geodésica em hectares

# Lei 12.651/2012, art. 12: os percentuais são ponderados pela área de cada tipologia
zones = [
    ReserveZone(area_ha=500.0, in_legal_amazon=True, typology=Typology.FOREST),
    ReserveZone(area_ha=300.0, in_legal_amazon=True, typology=Typology.CERRADO),
]
req = legal_reserve_requirement(zones)
req.required_ha  # 505.0 (80% de 500 + 35% de 300)
req.balance(existing_ha=350.0).status  # ReserveStatus.DEFICIT
```

### Configuração

As configurações são lidas de variáveis de ambiente com o prefixo `GEOSUITE_` ou de um arquivo `.env` (veja o [`.env.example`](.env.example)). O comando `geosuite info` mostra os valores em uso.

| Variável | Finalidade | Padrão |
| --- | --- | --- |
| `GEOSUITE_EE_PROJECT` | Projeto do Google Cloud registrado no Earth Engine | não definido |
| `GEOSUITE_EE_SERVICE_ACCOUNT_KEY` | Chave JSON de conta de serviço para o Earth Engine (servidores, CI); sem ela, usa as credenciais do usuário | não definido |
| `GEOSUITE_CACHE_DIR` | Cache local de dados | diretório de cache do usuário no sistema |
| `GEOSUITE_CACHE_TTL_DAYS` | Dias até um download em cache ser baixado de novo (`0`: nunca) | `30` |
| `GEOSUITE_HTTP_TIMEOUT` | Tempo máximo de leitura HTTP, em segundos | `30` |
| `GEOSUITE_HTTP_RETRIES` | Novas tentativas após timeout ou HTTP 429/5xx | `3` |
| `GEOSUITE_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` ou `ERROR` | `INFO` |
| `GEOSUITE_AUTHOR` | Responsável impresso no carimbo dos mapas | não definido |
| `GEOSUITE_ORGANIZATION` | Instituição impressa no carimbo dos mapas | não definido |

## Executando os scripts da v1

Os pipelines da v1 continuam rodando como antes, a partir de `legacy/`. Veja [legacy/README.md](legacy/README.md).

## Licença

MIT. Veja [LICENSE](LICENSE).

## Autor

Pedro Luiz Rodrigues Vaz de Melo, Engenheiro Florestal e Cientista de Dados Geoespaciais ([GitHub](https://github.com/PedroLuizskt)).
