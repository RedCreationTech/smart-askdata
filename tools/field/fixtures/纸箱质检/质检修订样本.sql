-- 仅创建新表。调用者向 psql 传入本次唯一的表名。
BEGIN;
CREATE TABLE field_bench.:"table" (
    sample_id integer PRIMARY KEY, batch_raw text, revision integer NOT NULL,
    score integer, thickness_um text NOT NULL, station text
);
INSERT INTO field_bench.:"table" VALUES
(1,' bx-007 ',1,75,'001200','A'),
(2,'BX-007',2,87,'001230','B'),
(3,'bx-007',2,89,'001250','B'),
(4,'0008',1,81,'000950','A'),
(5,'0008',2,59,'000930','A'),
(6,'   ',1,94,'001010',NULL),
(7,NULL,1,72,'001000','B'),
(8,'A-11',1,NULL,'001110',NULL),
(9,'a-11',1,60,'001100','B'),
(10,'A-11',2,101,'001130','A'),
(11,'0009',1,100,'002000','A'),
(12,'009',1,82,'001890','B'),
(13,'009',3,86,'001900',NULL);
COMMIT;
ANALYZE field_bench.:"table";
