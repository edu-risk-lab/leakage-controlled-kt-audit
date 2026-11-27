$seed = 1234
$OUT = "results/q1/ddr_downstream_gkt/ddr_downstream_gkt_seed1234.csv"

Write-Host "Training grid..."
python -m scripts.ddr_downstream --config configs/xes3g5m.yaml --model gkt --operators edge_drop node_drop prereq_preserve --ps 0.10 0.20 0.30 --experiment-seed $seed --perturb-seed $seed --out $OUT

Write-Host "Training anchors..."
python -m scripts.ddr_downstream --config configs/xes3g5m.yaml --model gkt --operators edge_drop node_drop --ps 0.90 --experiment-seed $seed --perturb-seed $seed --out $OUT

git add -f $OUT
git commit -m "Add seed 1234 results"
git push
