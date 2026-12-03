CREATE TABLE public.workshop_asset (asset_code varchar(12) PRIMARY KEY, asset_label text NOT NULL);
CREATE TABLE public.sensor_check (
  sample_id integer PRIMARY KEY,
  asset_code varchar(12) NOT NULL REFERENCES public.workshop_asset(asset_code),
  revision integer NOT NULL,
  inspection_state varchar(12),
  temperature integer,
  note text
);
COMMENT ON TABLE public.sensor_check IS '独立演练设备巡检记录';
COMMENT ON COLUMN public.sensor_check.asset_code IS '设备编码';
INSERT INTO public.workshop_asset VALUES
 ('HX-71','空气采样器'),('HX-72','温度采集器'),('HX-73','压力采集器'),
 ('HX-74','振动采集器'),('HX-75','流量采集器'),('HX-76','液位采集器');
INSERT INTO public.sensor_check VALUES
 (101,'HX-71',1,'PASS',21,'初测'),
 (102,'HX-71',2,'PASS',22,'复测'),
 (103,'HX-72',1,'PASS',NULL,'缺少温度'),
 (104,'HX-73',1,'REJECT',18,'状态不合格'),
 (105,'HX-74',1,'PASS',24,'旧记录'),
 (106,'HX-74',2,'PASS',25,'已复核'),
 (107,'HX-75',1,'PASS',29,'中文，特殊字符'),
 (108,'HX-76',1,'PASS',30,'初测'),
 (109,'HX-76',2,'PASS',31,'终测');
