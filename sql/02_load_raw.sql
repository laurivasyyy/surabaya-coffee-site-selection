/* =====================================================================
   02_load_raw.sql
   Purpose : load the located places and district population exactly as they are
   Source  : places_located.csv, population_kecamatan.csv 
   ===================================================================== */

USE surabaya_coffee;
GO

DROP TABLE IF EXISTS raw.places_located;
CREATE TABLE raw.places_located (
    place_key            NVARCHAR(50),
    name                 NVARCHAR(400),
    category             NVARCHAR(200),
    reviews              NVARCHAR(50),
    address              NVARCHAR(600),
    plus_code            NVARCHAR(50),
    price_band           NVARCHAR(100),
    status_at_collection NVARCHAR(100),
    n_search_batches     NVARCHAR(50),
    lat                  NVARCHAR(50),
    lng                  NVARCHAR(50),
    method               NVARCHAR(50),
    street               NVARCHAR(200),
    street_diag_km       NVARCHAR(50),
    street_type          NVARCHAR(50),
    precision_tier       NVARCHAR(50),
    kecamatan            NVARCHAR(100),
    kecamatan_source     NVARCHAR(50)
);

BULK INSERT raw.places_located
FROM '/var/opt/mssql/import/places_located.csv'
WITH (
    FORMAT = 'CSV',
    FIRSTROW = 2,
    FIELDQUOTE = '"',
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '0x0a',
    TABLOCK
);

DROP TABLE IF EXISTS raw.population_kecamatan;
CREATE TABLE raw.population_kecamatan (
    kecamatan  NVARCHAR(100),
    population NVARCHAR(50),
    population_year NVARCHAR(10)
);

BULK INSERT raw.population_kecamatan
FROM '/var/opt/mssql/import/population_kecamatan.csv'
WITH (
    FORMAT = 'CSV',
    FIRSTROW = 2,
    FIELDQUOTE = '"',
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '0x0a',
    TABLOCK
);

-- expect 17,676 and 31
SELECT 'raw.places_located' AS table_name, COUNT(*) AS row_count FROM raw.places_located
UNION ALL
SELECT 'raw.population_kecamatan', COUNT(*) FROM raw.population_kecamatan;

SELECT COUNT(*) AS rows_with_cr
FROM raw.places_located
WHERE kecamatan_source LIKE '%' + CHAR(13) + '%';

SELECT TOP (5) place_key, name, reviews, price_band, precision_tier
FROM raw.places_located
ORDER BY place_key;
