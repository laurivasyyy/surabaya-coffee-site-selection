/* =====================================================================
   03_build_clean.sql
   Purpose : typed, constrained copy of the raw layer; rows that fail a rule go to a rejects table
   Source  : raw.places_located, raw.population_kecamatan, raw.places_kecamatan_weights
             ->  clean.places, clean.places_rejected, clean.population_kecamatan, clean.places_kecamatan_weights
   ===================================================================== */

USE surabaya_coffee;
GO

SELECT DB_NAME() AS connected_to;

DROP TABLE IF EXISTS clean.stage_places_typed;
SELECT
    r.place_key                                              AS raw_place_key,
    NULLIF(LTRIM(RTRIM(r.place_key)), '')                    AS place_key,
    NULLIF(LTRIM(RTRIM(r.name)), '')                         AS name,
    NULLIF(LTRIM(RTRIM(r.category)), '')                     AS category,
    TRY_CAST(TRY_CAST(NULLIF(r.reviews, '') AS DECIMAL(18, 2)) AS INT)          AS reviews,
    NULLIF(r.reviews, '')                                    AS reviews_raw,
    NULLIF(LTRIM(RTRIM(r.address)), '')                      AS address,
    NULLIF(r.plus_code, '')                                  AS plus_code,
    NULLIF(r.price_band, '')                                 AS price_band,
    NULLIF(r.status_at_collection, '')                       AS status_at_collection,
    TRY_CAST(NULLIF(r.n_search_batches, '') AS INT)          AS n_search_batches,
    TRY_CAST(NULLIF(r.lat, '') AS DECIMAL(9, 6))             AS lat,
    TRY_CAST(NULLIF(r.lng, '') AS DECIMAL(9, 6))             AS lng,
    NULLIF(r.lat, '')                                        AS lat_raw,
    NULLIF(r.method, '')                                     AS method,
    NULLIF(r.street, '')                                     AS street,
    TRY_CAST(NULLIF(r.street_diag_km, '') AS DECIMAL(8, 3))  AS street_diag_km,
    NULLIF(r.street_type, '')                                AS street_type,
    NULLIF(r.precision_tier, '')                             AS precision_tier,
    NULLIF(r.kecamatan, '')                                  AS kecamatan,
    NULLIF(r.kecamatan_source, '')                           AS kecamatan_source,
    CAST(NULL AS VARCHAR(60))                                AS reject_reason
INTO clean.stage_places_typed
FROM raw.places_located AS r;

UPDATE clean.stage_places_typed
SET reject_reason = CASE
    WHEN place_key IS NULL OR LEN(place_key) <> 12                     THEN 'bad place_key'
    WHEN name IS NULL                                                  THEN 'missing name'
    WHEN reviews_raw IS NOT NULL AND reviews IS NULL                   THEN 'reviews not a number'
    WHEN reviews < 0                                                   THEN 'negative reviews'
    WHEN n_search_batches IS NULL OR n_search_batches < 1              THEN 'bad n_search_batches'
    WHEN lat_raw IS NOT NULL AND lat IS NULL                           THEN 'lat not a number'
    WHEN lat IS NOT NULL AND (lat NOT BETWEEN -7.36 AND -7.18
                              OR lng NOT BETWEEN 112.58 AND 112.86)    THEN 'point outside Surabaya box'
    WHEN precision_tier NOT IN ('exact', 'street', 'district', 'none', 'outside')
         OR precision_tier IS NULL                                     THEN 'unknown precision tier'
    WHEN precision_tier IN ('exact', 'street') AND lat IS NULL         THEN 'grid-grade without a point'
    WHEN precision_tier IN ('exact', 'street', 'district')
         AND kecamatan IS NULL                                         THEN 'located without a kecamatan'
    ELSE NULL
END;

GO

DROP TABLE IF EXISTS clean.places_kecamatan_weights;
DROP TABLE IF EXISTS clean.places;
CREATE TABLE clean.places (
    place_key            CHAR(12)       NOT NULL,
    name                 NVARCHAR(200)  NOT NULL,
    category             NVARCHAR(100)  NULL,
    reviews              INT            NULL,
    address              NVARCHAR(300)  NULL,
    plus_code            VARCHAR(12)    NULL,
    price_band           NVARCHAR(30)   NULL,
    status_at_collection NVARCHAR(50)   NULL,
    n_search_batches     INT            NOT NULL,
    lat                  DECIMAL(9, 6)  NULL,
    lng                  DECIMAL(9, 6)  NULL,
    locate_method        VARCHAR(10)    NULL,
    street               NVARCHAR(100)  NULL,
    street_diag_km       DECIMAL(8, 3)  NULL,
    street_type          VARCHAR(30)    NULL,
    precision_tier       VARCHAR(8)     NOT NULL,
    kecamatan            NVARCHAR(50)   NULL,
    kecamatan_source     VARCHAR(10)    NULL,
    CONSTRAINT pk_places PRIMARY KEY (place_key),
    CONSTRAINT ck_places_reviews CHECK (reviews >= 0),
    CONSTRAINT ck_places_n_search_batches CHECK (n_search_batches >= 1),
    CONSTRAINT ck_places_precision_tier CHECK (precision_tier IN ('exact', 'street', 'district', 'none', 'outside')),
    CONSTRAINT ck_places_kecamatan_source CHECK (kecamatan_source IN ('boundary', 'address', 'street', 'split', 'geocoder')),
    CONSTRAINT ck_places_locate_method CHECK (locate_method IN ('plus_code', 'overture', 'fuzzy', 'house_no', 'street', 'ov_street')),
    CONSTRAINT ck_places_point CHECK (
        (lat IS NULL AND lng IS NULL)
        OR (lat BETWEEN -7.36 AND -7.18 AND lng BETWEEN 112.58 AND 112.86))
);

INSERT INTO clean.places (
    place_key, name, category, reviews, address, plus_code, price_band, status_at_collection,
    n_search_batches, lat, lng, locate_method, street, street_diag_km, street_type, precision_tier,
    kecamatan, kecamatan_source)
SELECT
    place_key, name, category, reviews, address, plus_code, price_band, status_at_collection,
    n_search_batches, lat, lng, method, street, street_diag_km, street_type, precision_tier,
    kecamatan, kecamatan_source
FROM clean.stage_places_typed
WHERE reject_reason IS NULL;

GO

DROP TABLE IF EXISTS clean.places_rejected;
SELECT raw_place_key, name, reject_reason
INTO clean.places_rejected
FROM clean.stage_places_typed
WHERE reject_reason IS NOT NULL;

GO

/* ---------- clean.population_kecamatan ---------- */
DROP TABLE IF EXISTS clean.population_kecamatan;
CREATE TABLE clean.population_kecamatan (
    kecamatan  NVARCHAR(50) NOT NULL,
    population INT          NOT NULL,
    population_year SMALLINT    NOT NULL,
    CONSTRAINT pk_population_kecamatan PRIMARY KEY (kecamatan),
    CONSTRAINT ck_population_kecamatan_population CHECK (population > 0)
);

INSERT INTO clean.population_kecamatan (kecamatan, population, population_year)
SELECT
    LTRIM(RTRIM(kecamatan)),
    CAST(REPLACE(REPLACE(population, '.', ''), ',', '') AS INT),
    CAST(population_year AS SMALLINT)
FROM raw.population_kecamatan;

GO

/* ---------- clean.places_kecamatan_weights ---------- */
-- One row per place and kecamatan; weights add up to 1 per place. District totals use SUM(weight).
DROP TABLE IF EXISTS clean.places_kecamatan_weights;
CREATE TABLE clean.places_kecamatan_weights (
    place_key        CHAR(12)      NOT NULL,
    kecamatan        NVARCHAR(50)  NOT NULL,
    weight           DECIMAL(6, 4) NOT NULL,
    kecamatan_source VARCHAR(10)   NOT NULL,
    CONSTRAINT pk_places_kecamatan_weights PRIMARY KEY (place_key, kecamatan),
    CONSTRAINT fk_places_kecamatan_weights_places FOREIGN KEY (place_key) REFERENCES clean.places (place_key),
    CONSTRAINT fk_places_kecamatan_weights_population
        FOREIGN KEY (kecamatan) REFERENCES clean.population_kecamatan (kecamatan),
    CONSTRAINT ck_places_kecamatan_weights_weight CHECK (weight > 0 AND weight <= 1)
);

INSERT INTO clean.places_kecamatan_weights (place_key, kecamatan, weight, kecamatan_source)
SELECT
    LTRIM(RTRIM(place_key)),
    LTRIM(RTRIM(kecamatan)),
    CAST(weight AS DECIMAL(6, 4)),
    LTRIM(RTRIM(kecamatan_source))
FROM raw.places_kecamatan_weights;

GO

-- checks
SELECT
    (SELECT COUNT(*) FROM raw.places_located)    AS raw_rows,
    (SELECT COUNT(*) FROM clean.places)          AS clean_rows,
    (SELECT COUNT(*) FROM clean.places_rejected) AS rejected_rows,
    (SELECT COUNT(*) FROM raw.places_located)
      - (SELECT COUNT(*) FROM clean.places)
      - (SELECT COUNT(*) FROM clean.places_rejected) AS difference;

SELECT reject_reason, COUNT(*) AS rows_rejected
FROM clean.places_rejected
GROUP BY reject_reason
ORDER BY rows_rejected DESC;

SELECT
    precision_tier,
    COUNT(*) AS places,
    CAST(100.0 * COUNT(*) / SUM(COUNT(*)) OVER () AS DECIMAL(5, 1)) AS share_pct
FROM clean.places
GROUP BY precision_tier
ORDER BY places DESC;

SELECT DISTINCT p.kecamatan
FROM clean.places AS p
LEFT JOIN clean.population_kecamatan AS k
    ON k.kecamatan = p.kecamatan
WHERE p.kecamatan IS NOT NULL
  AND k.kecamatan IS NULL;

-- CHECK 5: weights add up to 1 for every place (rounding tolerance 0.001). Expect 0 rows.
SELECT place_key, SUM(weight) AS total_weight
FROM clean.places_kecamatan_weights
GROUP BY place_key
HAVING ABS(SUM(weight) - 1) > 0.001;

-- CHECK 6: weighted total = number of places with a kecamatan (expect equal; ~15,113)
SELECT
    CAST(SUM(w.weight) AS DECIMAL(10, 1))                                  AS weighted_places,
    (SELECT COUNT(*) FROM clean.places WHERE kecamatan IS NOT NULL)        AS places_with_kecamatan
FROM clean.places_kecamatan_weights AS w;

GO

-- staging table no longer needed
DROP TABLE IF EXISTS clean.stage_places_typed;
