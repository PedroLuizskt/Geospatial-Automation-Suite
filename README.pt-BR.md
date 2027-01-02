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
| 6 | Demais análises no Earth Engine | Concluída |
| 7 | Análises vetoriais via WFS do IBGE e serviços da ANA | Concluída |
| 8 | Dossiês de imóvel e municipal do CAR (SICAR) | Concluída |
| 9 | Orquestração, dossiê integrado e CLI final | Concluída |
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

O cliente do Earth Engine é instalado com `python -m pip install -e ".[dev,ee]"`, e o DuckDB da cópia GeoParquet do CAR com `".[parquet]"` (já incluído em `dev`). O script `python scripts/check_endpoints.py` faz um smoke test dos serviços externos que os adaptadores de dados vão usar. Convenções e gates de qualidade estão em [CONTRIBUTING.md](CONTRIBUTING.md).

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

## Temas raster no Earth Engine

Nove novos relatórios medem um tema raster em qualquer unidade e desenham uma página de mapa e uma de resumo, com o mesmo formato de comando:

```bash
geosuite relatorio declividade municipio "Juiz de Fora" --uf MG        # classes de relevo da EMBRAPA, NASADEM
geosuite relatorio textura-solo estado MG                              # grupamento textural 0-30 cm, MapBiomas Solo C3
geosuite relatorio carbono-solo municipio 3136702 --period 1985,2005,2024 # mapa do estoque (2024) e série
geosuite relatorio precipitacao estado MG --period 1991-2020           # normal do CHIRPS v3, mensal e anual
geosuite relatorio temperatura-superficie regiao Nordeste              # LST diurna do MODIS, 2013-2022
geosuite relatorio ndvi municipio "Juiz de Fora" --uf MG --period 2025 # Sentinel-2, mês mais limpo de 2025
geosuite relatorio evi estado MG --period 2025-08
geosuite relatorio tipologia-florestal amazonia-legal                  # florestas primárias e secundárias, 2020
geosuite relatorio pessoas-arvores estado MG                           # pessoas próximas a árvores (FAO), 2019
```

| Tema | Dados (Earth Engine) | Classes do mapa | Resumo |
| --- | --- | --- | --- |
| `declividade` | NASADEM (30 m) | 6 classes de relevo da EMBRAPA, em porcentagem | participação das classes, distribuição da declividade, altitude |
| `textura-solo` | MapBiomas Solo Coleção 3 (30 m) | grupamento textural do SiBCS, 0-30 cm | participação das classes |
| `carbono-solo` | MapBiomas Solo Coleção 3 (30 m, 1985-2024) | 9 classes de estoque (t/ha), último ano | participação das classes, estoque médio por ano, estoque total |
| `precipitacao` | Pêntadas do CHIRPS v3 (0,05°) | total anual médio, 10 classes | climatologia mensal, total de cada ano |
| `temperatura-superficie` | MODIS MOD11A2 v6.1 (1 km, até 2022) | LST diurna média, 9 classes | climatologia mensal, média de cada ano |
| `ndvi`, `evi` | Sentinel-2 L2A harmonizado + Cloud Score+ (10 m) | mediana dos pixels limpos do mês | participação das classes, cenas por mês |
| `tipologia-florestal` | Classificação florestal 2020 da NASA/ORNL (30 m) | floresta primária, secundária jovem e antiga | participação das classes |
| `pessoas-arvores` | TPP 2019 da FAO (100 m) | pessoas por hectare em terras agrícolas com 10% ou mais de cobertura arbórea, ou a até 1 km delas | participação das classes, quatro totais |

- **Receitas, não scripts.** Cada tema descreve como dado a imagem de que precisa (`geosuite.domain.layers`: uma banda armazenada, uma declividade, uma coleção reduzida por ano ou mês, um composto do Sentinel-2, classes ou intervalos de qualquer uma delas); o adaptador do Earth Engine a compila, e o seu JSON canônico é a chave do cache. Assets identificados por profundidade ou ano (`pick`) são consultados uma vez, seja o produto publicado como imagem, coleção ou pasta.
- **Estatísticas a partir de histogramas de área.** Nos temas contínuos, o servidor devolve a área da unidade em cada intervalo de valor (`ee.Reducer.sum().group()` sobre `ee.Image.pixelArea()`); assim, as áreas das classes, os quantis, a média e os extremos são todos ponderados pela área real do pixel e exatos até a largura do intervalo, e as partes de um estado simplesmente se somam. Os totais (estoque de carbono, pessoas) e as séries (chuva por ano e por mês) saem de somas de valor vezes área por banda.
- **Correções em relação à v1.** A declividade usa as seis classes da EMBRAPA em porcentagem (a v1 usava cinco, cortadas em graus, e nunca rodava: faltava `import os`); o carbono do solo passa para a Coleção 3; chuva e temperatura vêm de coleções documentadas em vez de rasters locais; o NDVI usa reflectância de superfície com Cloud Score+ em vez de Landsat 9 no topo da atmosfera, e o mês sai de um levantamento de cenas impresso no relatório.
- **Períodos.** O `--period` recebe os anos de uma série (`1985,2005,2024`), um intervalo de anos completos para uma normal climática (`1991-2020`; padrão: os últimos 30 anos completos para a chuva e 2013-2022 para a temperatura, porque depois de 2022 a passagem do Terra derivou de cerca de 10h30 para perto de 9h e esfria as temperaturas diurnas) ou um mês (`2025-08`; só o ano escolhe o seu mês mais limpo). Temas sem período o recusam.
- **Estados inteiros.** As requisições são divididas como no uso do solo; declividade e compostos contam como trabalho mais pesado, e as estatísticas do Sentinel-2 de estados usam pixels de cerca de 100 m. Os resultados ficam em cache e não expiram.
- **Arquivos.** PDF (mapa e resumo), um PNG por página, as medições em JSON e a área e a participação de cada classe em CSV.
- Os comandos também têm nomes em inglês: `slope`, `soil-texture`, `soil-carbon`, `precipitation`, `surface-temperature`, `ndvi`, `evi`, `forest-type` e `tree-proximate-people`, com `municipality|state|region|legal-amazon`.

O `tests/earthengine` mede cada tema numa amostra pequena de Juiz de Fora no Earth Engine real (`pytest tests/earthengine --run-ee -v`). Sem rede, a mesma análise roda no mundo demo de `geosuite.testing.demo`:

```python
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain import AOI, UF, Municipality
from geosuite.domain.catalog import get_theme
from geosuite.testing.demo import demo_gateway

aoi = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.60, -21.90, -43.20, -21.60),
)
gateway = demo_gateway(aoi.area_ha() * 10_000)  # EarthEngineClient no Earth Engine real
result = ThemeAnalysis(gateway, get_theme("slope")).run(aoi)
dominante = result.dominant()
assert dominante is not None and dominante.label == "Undulating (8-20%)"
declividade = result.statistic("slope")
assert declividade is not None and 10 < declividade.median < 20  # ponderada pela área
```

## Temas vetoriais do IBGE e da ANA

Cinco relatórios leem mapas vetoriais direto dos serviços oficiais de feições, sem arquivo baixado à mão, e desenham uma página de mapa e uma de resumo:

```bash
geosuite relatorio solos municipio "Juiz de Fora" --uf MG       # ordens de solo, BDiA/IBGE 1:250.000
geosuite relatorio geomorfologia estado MG                      # unidades e modelados do relevo
geosuite relatorio vegetacao municipio 3136702                  # tipos de vegetação e usos, 2017
geosuite relatorio biomas estado MG                             # limites dos biomas 1:250.000
geosuite relatorio hidrografia municipio "Juiz de Fora" --uf MG # BHO 2017 da ANA: rios e nascentes
geosuite relatorio hidrografia estado MG --network 50k          # cursos com 50 km² ou mais
```

| Tema | Serviço e camada | Classes do mapa | Resumo |
| --- | --- | --- | --- |
| `solos` | WFS do IBGE `CREN:PD_ORDEM` (BDiA, 1:250.000) | ordem do SiBCS | participação e área das classes |
| `geomorfologia` | WFS do IBGE `CREN:Geomorfologia_area_Brasil` | unidade geomorfológica | participação das unidades e dos modelados (`categoria`) |
| `vegetacao` | WFS do IBGE `CREN:vegetacao_area_brasil` (2017) | classe dominante da legenda composta | participação das classes e da vegetação pretérita |
| `biomas` | WFS do IBGE `CREN:lm_bioma_250` (lida inteira, uma vez) | bioma | participação das classes |
| `hidrografia` | trechos do ArcGIS da ANA `BHO2017_5K` (cursos com área de drenagem de pelo menos 5 km²) ou `BHO2017_50K` (pelo menos 50 km²) | ordem de Strahler de cada trecho, nascentes | comprimento por ordem, rios mais extensos, densidades de drenagem e de nascentes |

- **Serviços de feições, não arquivos.** `GetFeature` do WFS 2.0 com uma caixa em SIRGAS 2000 (`bbox=...,EPSG:4674`), só os atributos que o tema usa, paginado com `count`/`startIndex`; `query` do ArcGIS com um envelope, paginado com `resultOffset` enquanto o servidor indicar `exceededTransferLimit`. Cada página é conferida (um `ExceptionReport` OGC ou um `error` do ArcGIS respondidos com HTTP 200 são erro, nunca dado), guardada no cache compactada com gzip e não expira: uma edição publicada não muda, e `--refresh` a lê de novo.
- **Recortes e medidas locais.** Polígonos inválidos são reparados e recortados pela unidade com as operações vetorizadas do shapely 2 (feições inteiramente dentro ficam inteiras). Áreas são planas em SIRGAS 2000 / Brazil Albers (EPSG:10857), a projeção das áreas oficiais do IBGE; comprimentos são geodésicos.
- **Classes vindas dos dados.** Os nomes das classes são os que o IBGE publica (em português, também nos relatórios em inglês). As cores seguem a classe (ordens do SiBCS, formações vegetais, água em azul); o mapa desenha até 12 classes e agrupa as menores como outras classes, enquanto tabelas, CSV e GeoPackage mantêm todas.
- **Drenagem.** A ANA serve duas redes derivadas da BHO multiescalas 2017: a 5k mantém os cursos d'água com área de drenagem de pelo menos 5 km², a 50k os de pelo menos 50 km², e as duas mantêm todos os trechos de domínio federal. Unidades de até 20.000 km² leem a rede 5k, as maiores a rede 50k, generalizada no servidor a cerca de 100 m (`--network` troca a escolha). O comprimento de um trecho dentro da unidade é o comprimento da ANA (`NUCOMPTREC`) vezes a fração da linha dentro dela; nascente é o início de um trecho em que nenhum outro deságua (`NUTRJUS`), contada quando fica dentro da unidade, ou seja, uma cabeceira da rede lida, não toda nascente do terreno. Sem os cursos menores, densidade de drenagem e nascentes ficam abaixo das de uma hidrografia 1:50.000 completa: servem para comparar unidades lidas com a mesma rede e não se classificam pelas faixas de Villela e Mattos (1975), feitas para redes completas. Juiz de Fora, por exemplo, tem 825 km de trechos 5k, 0,57 km/km² e 77 nascentes.
- **Arquivos.** PDF (mapa e resumo), um PNG por página, o resultado em JSON, a área de cada classe (o comprimento de cada ordem) em CSV e os recortes na unidade em GeoPackage (`classes`, ou `stretches` e `springs`).
- **Unidades.** Municípios e estados. O primeiro relatório de um estado baixa milhares de feições (centenas de megabytes para geomorfologia e vegetação de Minas Gerais), página por página; os seguintes leem o cache.
- Nomes em inglês: `soils`, `geomorphology`, `vegetation`, `biomes` e `hydrography`, com `municipality|state`.

**Diferenças frente à v1.** Vêm da troca de fonte e de escala, não do método:

| Tema | v1 | v2 | Diferença esperada |
| --- | --- | --- | --- |
| Solos | `Solos_5000.shp`, 1:5.000.000, campo `DSC_COMPO1` | BDiA 1:250.000, ordem de solo | a principal: em 1:5.000.000 um município cai em uma ou duas unidades de mapeamento nomeadas por associações de solos; em 1:250.000 o menor polígono mapeável é cerca de 400 vezes menor em área, então a mesma unidade mostra mais ordens, surgem classes pequenas e as participações mudam |
| Vegetação, geomorfologia | shapefiles do mesmo mapeamento 1:250.000, baixados à mão e editados (`*_corrigido`) | a edição de 2017 do WFS, sem edição | pequena, nas bordas dos polígonos corrigidos à mão |
| Biomas | `Biomas_Brasil_IBGE.shp` | `lm_bioma_250` (1:250.000) | pequena, ao longo dos limites entre biomas |
| Hidrografia | rios da BHO e os pontos `Início do Curso D´água` | trechos da BHO 2017 (5k ou 50k); nascentes pela topologia da rede | a v2 conta só as cabeceiras de cursos com área de drenagem de pelo menos 5 km² (50 km² em unidades grandes), então comprimentos, densidades e nascentes dependem desse limite e se comparam entre unidades lidas com a mesma rede |

`tests/integration/test_vector_sources_live.py` lê cada camada numa caixa pequena de Juiz de Fora e mede os solos e a drenagem do município inteiro nos servidores reais (`pytest tests/integration/test_vector_sources_live.py --run-integration -v`). Sem rede, as mesmas análises rodam no mundo de demonstração de `geosuite.testing.vector_demo`:

```python
from shapely.geometry import box

from geosuite.analyses.drainage import DrainageAnalysis
from geosuite.analyses.vectors import VectorThemeAnalysis
from geosuite.domain import AOI, UF, Municipality
from geosuite.domain.vector_themes.drainage import HYDROGRAPHY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.testing.vector_demo import demo_features

aoi = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.60, -21.90, -43.20, -21.60),
)
servico = demo_features(aoi.geometry.bounds)  # FeatureClient nos servidores reais
solos = VectorThemeAnalysis(servico, SOILS).run(aoi).result
dominante = solos.dominant()
assert dominante is not None and dominante.label == "Latossolo"
assert abs(solos.mapped_share - 1) < 0.001  # áreas em Brazil Albers, recortadas pela unidade
drenagem = DrainageAnalysis(servico, HYDROGRAPHY).run(aoi).result
assert drenagem.network == "5k" and drenagem.springs == 6
```

## Imóveis e dossiês municipais do CAR

Dois relatórios leem o Cadastro Ambiental Rural (CAR) dos serviços web do SICAR, sem CSV, GeoPackage ou shapefile exportado à mão:

```bash
geosuite relatorio car imovel MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2     # um imóvel, pelo código
geosuite relatorio car imovel MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2 \
    --zip MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2_Feições.zip           # sem rede, pelo zip do portal
geosuite relatorio car municipio Buritizeiro --uf MG                          # todos os imóveis de um município
geosuite relatorio car municipio 3109402 --source parquet --lang en           # pela cópia GeoParquet
```

| Relatório | Fontes | Mapa | Resumo |
| --- | --- | --- | --- |
| `imovel` (`property`) | perímetro: GeoServer do SICAR `sicar:sicar_imoveis_<uf>`; temas declarados: WFS da consulta pública (`consulta_publica`, 51 camadas); biomas: IBGE `CREN:lm_bioma_250` | os temas declarados sobre o mapa de fundo: vegetação nativa, área consolidada, hidrografia, APP e APP a recompor preenchidas; Reserva Legal, uso restrito, servidões e relevo hachurados por cima | quadro geral de áreas, cada tema declarado com área medida e declarada, balanço de Reserva Legal por bioma e Amazônia Legal |
| `municipio` (`municipality`) | GeoServer do SICAR filtrado por `cod_municipio_ibge` (ou a cópia GeoParquet pelo prefixo do código CAR); limite do IBGE | perímetros por situação, os ativos por cima | número e área declarada por situação, tipo, classe de tamanho (módulos fiscais) e condição; maiores imóveis; quanto do município os imóveis ativos cobrem, com sobreposições contadas uma vez |

- **Acesso ([ADR 0001](docs/adr/0001-sicar-access.md)).** O GeoServer do SICAR só negocia TLS 1.2 com troca de chaves RSA estática, que a lista padrão de cifras do Python deixa de fora; por isso o cliente HTTP monta, só para `https://geoserver.car.gov.br`, um transporte cujo contexto acrescenta `RSA+AESGCM` à lista do Python. O certificado e o nome do servidor continuam verificados, e todos os outros servidores ficam com o padrão. Um imóvel é uma requisição com `CQL_FILTER=cod_imovel='<código>'`; um município é lido pelo código IBGE em páginas de 1.000 ordenadas por `cod_imovel`. Os temas vêm do WFS da consulta pública, seis camadas por requisição, cada feição com o nome do tema no SICAR e a área declarada. As leituras ficam no cache com a validade normal (`GEOSUITE_CACHE_TTL_DAYS`), porque o cadastro muda todo dia; `--refresh` lê de novo.
- **Áreas em UTM, como o SICAR as declara.** Toda área de um imóvel é plana na zona UTM do imóvel, em SIRGAS 2000: o MG-3121605-0C5F...38E2 mede 35.535,1827 ha, exatamente a área declarada (Brazil Albers dá 35.550,7 ha e o elipsoide 35.550,1 ha). Os temas são recortados pelo perímetro e os polígonos de um mesmo grupo são dissolvidos, de modo que sobreposições contam uma vez; quando um polígono declarado ultrapassa o limite, a tabela mostra as duas áreas.
- **Reserva Legal ponderada por área.** A exigência da Lei 12.651/2012, art. 12, é somada sobre as partes do imóvel em cada bioma do IBGE, dentro ou fora da Amazônia Legal (LC 124/2007; o Maranhão dividido em 44°O), cada uma com o seu percentual (80% floresta, 35% cerrado, 20% campos gerais dentro; 20% fora). Na Amazônia Legal, a formação é aproximada pelo bioma. As reduções do art. 12, §§ 4º e 5º, o cômputo de APP na RL (art. 15), as regras de transição (arts. 67 e 68) e o desconto de servidões ficam fora do balanço e são citados nas observações.
- **O zip do portal.** `--zip` lê o perímetro e os temas de um imóvel do zip que uma pessoa baixou da consulta pública (os zips internos de shapefiles em UTF-8, ou a pasta onde foram descompactados). O download fica atrás de um captcha que este código nunca toca.
- **A cópia GeoParquet.** `--source parquet` lê perímetros da cópia que o WRI publica no Source Cooperative, com DuckDB e requisições HTTP por faixa (o arquivo é ordenado no espaço: Buritizeiro lê 3 de 212 grupos de linhas). É uma cópia de terceiros, com licença "other", que pode estar atrasada em relação ao SICAR e não tem o código IBGE; por isso o carimbo e as observações dizem isso, e um município é escolhido pelo prefixo do código CAR.
- **Arquivos.** PDF (mapa e resumo), um PNG por página, o resultado em JSON, um CSV (o quadro geral de um imóvel, ou uma linha por imóvel de um dossiê) e um GeoPackage (`perimeter` e `themes`, ou `properties`).
- Nomes em inglês: `property` e `municipality`.

**Diferenças em relação à v1.**

| Item | v1 | v2 |
| --- | --- | --- |
| Entradas | um CSV estadual e um GeoPackage exportados à mão; a pasta de shapefiles de um imóvel | os serviços web do SICAR, por código CAR ou por município; o zip do portal lido como vem |
| Reserva Legal | um percentual para o imóvel inteiro: o primeiro bioma encontrado (`.iloc[0]`) e a Amazônia Legal testada com `intersects` | um percentual para cada parte do imóvel, por bioma e Amazônia Legal, somado |
| Áreas | a coluna `area` dos arquivos | medidas na zona UTM do imóvel, iguais às áreas declaradas |
| Tabelas municipais | 25 imóveis por página (107 páginas para Buritizeiro/MG) | uma página de resumo, todos os imóveis no CSV e no GeoPackage |
| Contagens | o retrato do CSV exportado | o cadastro no dia do relatório |

`tests/integration/test_car_sources_live.py` lê o MG-3121605-0C5F...38E2 do GeoServer do SICAR e da consulta pública, caracteriza o imóvel, lista todos os imóveis de Buritizeiro/MG e, com o DuckDB instalado, lê a cópia GeoParquet (`pytest tests/integration/test_car_sources_live.py --run-integration -v`). Sem rede, as análises rodam no mundo de demonstração de `geosuite.testing.car_demo`:

```python
from shapely.geometry import box

from geosuite.analyses.car_property import PropertyCharacterization
from geosuite.core.forest_code import ReserveStatus
from geosuite.domain.car_property import AreaKey
from geosuite.domain.features import Feature
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS
from geosuite.testing import FakeFeatureService
from geosuite.testing.car_demo import DEMO_CODE, FakeCarRepository, FakeCarThemes, demo_property

imovel, temas = demo_property(DEMO_CODE, (-43.95, -18.20, -43.85, -18.10))
# Nos serviços reais: FeatureClient (WFS do IBGE), SicarGeoServer e ConsultaThemes (SICAR)
biomas = FakeFeatureService(
    {BIOME_LIMITS.name: [Feature(box(-50, -25, -40, -10), {"bioma": "Cerrado"})]}
)
perimetro = FakeCarRepository([imovel]).property(DEMO_CODE)
declarados = FakeCarThemes({DEMO_CODE: temas}).themes(DEMO_CODE)
resultado = PropertyCharacterization(biomas).run(perimetro, declarados).result
assert resultado.crs == "EPSG:31983"  # SIRGAS 2000 / UTM zona 23S, onde o SICAR mede
assert round(resultado.area(AreaKey.LEGAL_RESERVE).share, 2) == 0.25
# Cerrado, fora da Amazônia Legal: 20% do imóvel
assert round(resultado.legal_reserve.effective_fraction, 4) == 0.2
assert resultado.legal_reserve.status is ReserveStatus.SURPLUS
```

## Dossiê integrado a partir de um job TOML

`geosuite dossier` lê um arquivo de job e grava um PDF por unidade territorial com todos os temas pedidos: uma página de sumário e, depois, as páginas de cada tema, com marcadores no PDF para os temas e suas páginas.

```bash
geosuite dossier examples/jobs/municipio_juiz_de_fora.toml --check    # só o plano: unidades, temas, pasta
geosuite dossier examples/jobs/municipio_juiz_de_fora.toml            # todos os temas do geosuite em um PDF
geosuite dossier examples/jobs/imovel_car.toml                        # um imóvel do CAR a partir do código
geosuite dossier examples/jobs/lote_zona_da_mata.toml --workers 6     # três municípios, um PDF para cada
```

Um job é um arquivo TOML curto ([`examples/jobs/`](examples/jobs/)):

```toml
title = "Dossiê territorial de Juiz de Fora"

[output]
folder = "outputs"    # relativa à pasta em que o geosuite roda
paper = "a3"          # a4, a3, a2, a1 ou ief-tr
basemap = "esri"      # esri, osm ou none
lang = "pt"           # pt ou en
data = true           # JSON, CSV e GeoPackage de cada tema ao lado do PDF

[run]
workers = 4           # temas medidos ao mesmo tempo (1 a 16)
strict = false        # true: para no primeiro tema que falhar

[[units]]             # uma tabela por unidade: municipality (+ uf), state, region, legal-amazon ou car
municipality = "Juiz de Fora"
uf = "MG"

[themes]              # true para o padrão, ou uma tabela de opções
location = true
land-cover = { years = "default", transitions = true }
slope = true
precipitation = { period = "1991-2020" }
hydrography = true
car = { source = "wfs" }
```

| Seção | Chaves |
| --- | --- |
| `[output]` | `folder`, `paper`, `basemap`, `lang`, `data`, `png`, `author`, `organization` (as duas últimas substituem `GEOSUITE_AUTHOR` e `GEOSUITE_ORGANIZATION`) |
| `[run]` | `workers`, `strict`, `quality` (detalhe do limite do IBGE: `minima`, `intermediaria` ou `maxima`), `date` (o dia que resolve períodos como `last-12-months`) |
| `[[units]]` | `municipality` com `uf` opcional, `state`, `region`, `legal-amazon = true`, ou `car` com `archive` opcional (o zip do portal) |
| `[themes]` | `location` (`kmz`), `land-cover` (`years`, `transitions`, `maps`), os nove temas raster (`period`), os cinco temas vetoriais (`hydrography` aceita `network`: `5k` ou `50k`), `car` (`source`: `wfs` ou `parquet`) |

As chaves do job e os nomes dos temas ficam em inglês (`soil-carbon`, não `carbono-solo`); um nome desconhecido interrompe o job e lista os temas disponíveis.

- **Conferido antes de qualquer download.** O job é validado inteiro: chaves desconhecidas, uma `uf` sem município, duas unidades na mesma tabela, um código do CAR malformado, um período em tema que não tem período e anos fora da coleção do MapBiomas param com o nome do arquivo, a chave e o motivo (código de saída 78). `--check` imprime o plano e não baixa nada. Temas que não servem para uma unidade ficam fora do plano dela e são listados: os temas vetoriais são lidos para municípios, estados e imóveis do CAR, e o tema CAR para municípios e imóveis (o dossiê municipal de cadastros, ou a caracterização do imóvel).
- **Medidos ao mesmo tempo, desenhados um a um.** Cada tema é medido em um pool de `workers` threads: o limite é baixado uma vez e compartilhado, as estatísticas do Earth Engine e os pixels do mapa na grade exata do quadro impresso são calculados ali, e os adaptadores HTTP, o cache em disco (um download por entrada, qualquer que seja o número de threads) e a sessão do Earth Engine podem ser compartilhados. As páginas são então desenhadas na thread principal, na ordem do sumário, porque o Matplotlib não é thread-safe, e gravadas no PDF à medida que são desenhadas; assim um dossiê de 40 páginas nunca guarda 40 figuras na memória. A página de sumário é desenhada por último, com os números de página reais, e juntada na frente com o pikepdf; o texto é embutido como TrueType, então o PDF aceita busca.
- **Um tema que falha não para o dossiê.** Ele fica no sumário como "não gerado", com o motivo, a execução termina com código de saída 1, e os outros temas e unidades são gravados. `--strict` (ou `strict = true`) para na primeira falha.
- **Arquivos.** `<unidade>_dossie.pdf` (`_dossier.pdf` em inglês), o manifesto `<unidade>_dossie.json` (cada tema com status, páginas, fonte, resultado em uma linha, arquivos e segundos de medição e de desenho) e, com `data = true`, o JSON, o CSV e o GeoPackage de cada tema na pasta `<unidade>_dossie/`. `--output-dir`, `--workers`, `--strict`, `--refresh` e `--offline` substituem o job. Alias em português: `dossie`.

O plano de um job vem das mesmas funções em Python:

```python
import datetime

from geosuite.workflows.jobs import parse_job, plan_job

job = parse_job(
    """
    [[units]]
    municipality = "Viçosa"
    uf = "MG"

    [[units]]
    region = "SE"

    [themes]
    land-cover = { years = "last", transitions = false }
    slope = true
    soils = true
    """,
    name="lote.toml",
)
vicosa, sudeste = plan_job(job, datetime.date(2026, 12, 30))
assert [theme.key for theme in vicosa.themes] == ["land-cover", "slope", "soils"]
assert vicosa.themes[0].years == (2025,)
# O mapa de solos é um tema vetorial: lido para municípios, estados e imóveis do CAR
assert [theme.key for theme in sudeste.themes] == ["land-cover", "slope"]
assert [key for key, _reason in sudeste.skipped] == ["soils"]
```

## Diagnóstico do ambiente e cache

`geosuite doctor` confere aquilo de que um relatório depende e diz como corrigir o que falta, uma linha por verificação com `[OK]`, `[AVISO]` ou `[ERRO]` (código de saída 1 quando alguma falha):

```bash
geosuite doctor              # Python, PROJ, GDAL, cache, fontes, extras, credenciais do Earth Engine e os serviços web
geosuite doctor --offline    # tudo menos os serviços web
geosuite doctor --ee         # também abre uma sessão do Earth Engine e faz uma requisição
```

- **PROJ e GDAL.** Uma transformação para SIRGAS 2000 / Brazil Albers (EPSG:10857) exige um banco EPSG da versão 12 ou mais nova; um `proj.db` antigo no caminho, muitas vezes deixado por uma instalação do PostGIS ou do QGIS via `PROJ_DATA`, `PROJ_LIB` ou `GDAL_DATA`, é apontado junto com a variável que o indica. O GDAL precisa gravar GeoPackage, GeoJSON, FlatGeobuf e shapefile.
- **Earth Engine.** O projeto (`GEOSUITE_EE_PROJECT`), a chave da conta de serviço ou as credenciais de usuário do `earthengine authenticate` e, com `--ee`, uma requisição de verdade.
- **Serviços web.** Uma requisição pequena a cada fonte: IBGE Localidades e Malhas, o geoserver do IBGE, o servidor ArcGIS da ANA, o GeoServer do SICAR (com as configurações de TLS do [ADR 0001](docs/adr/0001-sicar-access.md)), o WFS da consulta pública e o mapa de fundo World Imagery.

`geosuite cache` mostra e limpa o cache local:

```bash
geosuite cache info                                 # entradas, tamanho e datas de download de cada fonte, e os tiles do mapa de fundo
geosuite cache clear --namespace sicar              # só as respostas do SICAR
geosuite cache clear --older-than 90                # entradas baixadas há mais de 90 dias
geosuite cache clear --namespace earthengine --yes  # resultados do Earth Engine, sem perguntar
geosuite cache clear --tiles                        # só os tiles do mapa de fundo
geosuite cache clear --all                          # tudo
```

Os resultados do Earth Engine e as páginas dos serviços de feições do IBGE e da ANA nunca expiram, porque uma edição publicada não muda; `cache clear` (ou `--refresh`) é o jeito de calculá-los ou lê-los de novo. Os limites, as respostas do SICAR e os outros downloads são baixados de novo depois de `GEOSUITE_CACHE_TTL_DAYS`. `clear` pergunta antes de remover qualquer coisa, a menos que se passe `--yes`.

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
