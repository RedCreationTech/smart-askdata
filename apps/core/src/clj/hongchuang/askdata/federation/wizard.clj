(ns hongchuang.askdata.federation.wizard
  "跨源向导的 SQL 生成 (智治引擎 M4, 指标4 的 4-A4: 视图定义低代码)。

  用户在界面上选数据源、选实体 (表)、配关联键、勾字段与聚合, 这里把这份结构化配置
  翻译成一份跨源 SELECT。生成的语句仍走联邦视图原有的白名单校验与 DuckDB 执行路径,
  表一律带数据源前缀 (`数据源.schema.表`), 过滤值一律用命名参数 ($f0), 不做字符串拼接。"
  (:require
   [clojure.string :as str]))

(def ident-re #"^[A-Za-z_][A-Za-z0-9_$#]*$")

(def agg-ops {"count" "COUNT" "sum" "SUM" "avg" "AVG" "min" "MIN" "max" "MAX"})
(def cmp-ops {"=" "=" "<>" "<>" "!=" "<>" "<" "<" "<=" "<=" ">" ">" ">=" ">=" "like" "LIKE"})
(def join-types {"inner" "JOIN" "left" "LEFT JOIN" "right" "RIGHT JOIN" "full" "FULL JOIN"})

(defn- fail [code message]
  (throw (ex-info message {:status 422 :code code})))

(defn- ident! [what s]
  (let [s (str (or s ""))]
    (when-not (re-matches ident-re s)
      (fail "federation.wizard_identifier" (str what " “" s "” 不合法: 只允许字母、数字、下划线和 $#")))
    s))

(defn- qi [s] (str "\"" (str/replace (str s) "\"" "\"\"") "\""))

(defn- source-ref [source schema table]
  (str (qi source) (when-not (str/blank? (str schema)) (str "." (qi schema))) "." (qi table)))

(defn- normalize-entity [i e]
  (let [cols (or (seq (:columns e)) (seq (:fields e)))]
    {:i i
     :alias (str "t" i)
     :source (ident! "数据源编码" (:source e))
     :schema (when-not (str/blank? (str (:schema e))) (ident! "Schema" (:schema e)))
     :table (ident! "表名" (:table e))
     :columns (mapv (fn [c]
                      (let [c (if (map? c) c {:name c})
                            agg (:agg c)]
                        (when (and agg (not (contains? agg-ops (str/lower-case (str agg)))))
                          (fail "federation.wizard_agg" (str "不支持的聚合函数: " agg)))
                        {:name (ident! "字段名" (:name c))
                         :agg (when agg (get agg-ops (str/lower-case (str agg))))}))
                    cols)}))

(defn- entity-sql [e] (source-ref (:source e) (:schema e) (:table e)))

(defn- resolve-side [entities side what]
  (let [i (int (or (:entity side) -1))
        e (get entities i)]
    (when-not e
      (fail "federation.wizard_ref" (str what " 指向的实体不存在")))
    (let [col (ident! "字段名" (:column side))]
      (when-not (contains? (set (map :name (:columns e))) col)
        (fail "federation.wizard_ref" (str what " 的字段 “" col "” 不在所选字段里")))
      {:alias (:alias e) :column col :entity i})))

(defn- filter-clauses [entities filters]
  (let [params (atom {})
        n (atom 0)]
    (let [clauses (for [f filters
                       :let [i (int (or (:entity f) -1))
                             e (get entities i)
                             col (ident! "字段名" (:column f))
                             raw-op (str/lower-case (str (:op f)))
                             op (get cmp-ops raw-op)
                             alias (:alias e)]
                       :when (and e op (contains? (set (map :name (:columns e))) col))
                       :let [null? (contains? #{"is null" "is not null"} raw-op)
                             pname (str "f" @n)
                             _ (when-not null? (swap! n inc))
                             clause (if null?
                                       (str alias "." col (if (= "is null" raw-op) " IS NULL" " IS NOT NULL"))
                                       (do (swap! params assoc pname (str (:value f)))
                                           (str alias "." col " " (if (= "LIKE" op) (str "LIKE $" pname) (str op " $" pname)))))]
                       :when clause]
                   clause)]
    [(vec clauses) @params])))

(defn- select-items [entities]
  (let [counts (frequencies (mapcat (fn [e] (map :name (:columns e))) entities))
        dup (set (filter #(> (get counts %) 1) (keys counts)))]
    (vec (for [e entities
               c (:columns e)
               :let [expr (if (:agg c) (str (:agg c) "(" (:alias e) "." (:name c) ")") (str (:alias e) "." (:name c)))
                     out (if (contains? dup (:name c)) (str (:alias e) "__" (:name c)) (:name c))]]
           (str expr " AS " out)))))

(defn- group-items [entities]
  (vec (for [e entities
             c (:columns e)
             :when (not (:agg c))]
         (str (:alias e) "." (:name c)))))

(defn- join-lines [entities joins]
  (vec (for [j joins
             :let [l (resolve-side entities (:left j) "左侧")
                   r (resolve-side entities (:right j) "右侧")
                   typ (get join-types (str/lower-case (str (:type j))) "JOIN")
                   e (get entities (:entity r))]]
         (str typ " " (entity-sql e) " AS " (:alias r)
              " ON " (:alias r) "." (:column r) " = " (:alias l) "." (:column l)))))

(defn- build-join [entities joins filters aggregates]
  (let [base (first entities)
        _ (when (empty? (mapcat :columns entities))
            (fail "federation.wizard_no_column" "至少要选一个输出字段"))
        [where params] (filter-clauses entities filters)
        items (select-items entities)
        by (when aggregates (group-items entities))
        lines (cond-> [(str "SELECT " (str/join ", " items))
                       (str "FROM " (entity-sql base) " AS " (:alias base))]
                (seq (join-lines entities joins)) (conj (str/join "\n" (join-lines entities joins)))
                (seq where) (conj (str "WHERE " (str/join " AND " where)))
                (seq by) (conj (str "GROUP BY " (str/join ", " by))))]
    {:sql (str/join "\n" lines) :params params}))

(defn- build-union [entities]
  (let [head (:columns (first entities))]
    (when (empty? head)
      (fail "federation.wizard_no_column" "至少要选一个输出字段"))
    (doseq [e entities]
      (when-not (= (count (:columns e)) (count head))
        (fail "federation.wizard_union_columns"
              (str "UNION 各分支字段数必须一致: "
                   (str/join " / " (map (fn [x] (str (:table x) "(" (count (:columns x)) ")")) entities))))))
    (str/join "\nUNION ALL\n"
              (for [e entities
                    :let [cols (:columns e)]]
                (str "SELECT "
                     (str/join ", " (for [[c base] (map vector cols head)]
                                      (str (:alias e) "." (:name c) " AS " (:name base))))
                     "\nFROM " (entity-sql e) " AS " (:alias e))))))

(defn generate
  "结构化向导配置 → 跨源 SELECT。返回 {:sql :sources :params :entities}。

  配置: {:mode \"join\"|\"union\"
         :entities [{:source :schema :table :columns [{:name :agg}]}]
         :joins [{:type :left {:entity :column} :right {:entity :column}}]
         :filters [{:entity :column :op :value}]
         :aggregates true}"
  [{:keys [entities joins filters aggregates mode]}]
  (let [raw (vec entities)]
    (when (empty? raw)
      (fail "federation.wizard_no_entity" "至少要选一个实体 (表)"))
    (let [entities (mapv normalize-entity (range) raw)
          mode (str/lower-case (str (or mode "join")))
          out (if (= "union" mode)
                {:sql (build-union entities) :params {}}
                (build-join entities joins filters aggregates))]
      {:sql (:sql out)
       :params (:params out)
       :sources (vec (distinct (map :source entities)))
       :entities (mapv (fn [e] {:source (:source e) :schema (:schema e) :table (:table e)
                                :alias (:alias e) :columns (mapv :name (:columns e))})
                        entities)})))
