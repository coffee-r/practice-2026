<?php
// 現行（legacy）の変異体を作る。scripts/legacy_mutate.py が呼ぶ部品。
// 使い方: php scripts/legacy_mutants.php <vendor/autoload.php> <legacy/application> < 範囲の JSON  → 標準出力に JSON
//   入力: [{"file": "controllers/X.php", "ranges": [[開始行, 終了行], ...]}, ...]（application/ からの相対パス）
//   出力: [{"file", "line", "method", "mutator", "start", "end", "replacement", "minus", "plus"}, ...]
//         start と end はファイルの中のバイトの位置（end を含む）。その区間を replacement に置き換えると変異体になる。
// 構文解析は nikic/php-parser（target/vendor を借りる。legacy_index.php と同じ）。

[$_, $autoload, $app] = $argv + [null, null, null];
if (!$autoload || !$app || !is_file($autoload) || !is_dir($app)) {
    fwrite(STDERR, "使い方: php legacy_mutants.php <vendor/autoload.php> <legacy/application> < ranges.json\n");
    exit(2);
}
require $autoload;

use PhpParser\Node;
use PhpParser\Node\Expr;
use PhpParser\Node\Expr\BinaryOp;
use PhpParser\NodeTraverser;
use PhpParser\NodeVisitorAbstract;
use PhpParser\ParserFactory;

// 演算子の入れ替え（Infection の既定の変異の一部と同じ考え方）
const SWAP = [
    BinaryOp\Smaller::class => ['<', '<=', 'LessThan'],
    BinaryOp\SmallerOrEqual::class => ['<=', '<', 'LessThanOrEqualTo'],
    BinaryOp\Greater::class => ['>', '>=', 'GreaterThan'],
    BinaryOp\GreaterOrEqual::class => ['>=', '>', 'GreaterThanOrEqualTo'],
    BinaryOp\Equal::class => ['==', '!=', 'Equal'],
    BinaryOp\NotEqual::class => ['!=', '==', 'NotEqual'],
    BinaryOp\Identical::class => ['===', '!==', 'Identical'],
    BinaryOp\NotIdentical::class => ['!==', '===', 'NotIdentical'],
    BinaryOp\BooleanAnd::class => ['&&', '||', 'LogicalAnd'],
    BinaryOp\BooleanOr::class => ['||', '&&', 'LogicalOr'],
    BinaryOp\LogicalAnd::class => ['and', 'or', 'LogicalLowerAnd'],
    BinaryOp\LogicalOr::class => ['or', 'and', 'LogicalLowerOr'],
    BinaryOp\Plus::class => ['+', '-', 'Plus'],
    BinaryOp\Minus::class => ['-', '+', 'Minus'],
    BinaryOp\Mul::class => ['*', '/', 'Multiplication'],
    BinaryOp\Div::class => ['/', '*', 'Division'],
];

final class Mutants extends NodeVisitorAbstract
{
    public array $out = [];
    private array $methods = [];

    public function __construct(private string $file, private string $code, private array $ranges)
    {
    }

    private function inRange(int $line): bool
    {
        foreach ($this->ranges as [$a, $b]) {
            if ($line >= $a && $line <= $b) {
                return true;
            }
        }
        return false;
    }

    private function text(Node $n): string
    {
        return substr($this->code, $n->getStartFilePos(), $n->getEndFilePos() - $n->getStartFilePos() + 1);
    }

    private function lineText(int $line): string
    {
        static $cache = [];
        $key = $this->file;
        $cache[$key] ??= explode("\n", $this->code);
        return trim($cache[$key][$line - 1] ?? '');
    }

    private function add(Node $n, string $mutator, int $start, int $end, string $replacement): void
    {
        $line = $n->getStartLine();
        if (!$this->inRange($line)) {
            return;
        }
        // 変えた行（plus）は、元の行の中の置き換える部分だけを差し替えて作る（1行に収まらないものは置き換えの文字列）
        $lineStart = strrpos(substr($this->code, 0, $start), "\n");
        $lineStart = $lineStart === false ? 0 : $lineStart + 1;
        $lineEnd = strpos($this->code, "\n", $end);
        $lineEnd = $lineEnd === false ? strlen($this->code) : $lineEnd;
        $plus = substr($this->code, $lineStart, $start - $lineStart) . $replacement . substr($this->code, $end + 1, $lineEnd - $end - 1);
        $this->out[] = [
            'file' => $this->file,
            'line' => $line,
            'method' => end($this->methods) ?: '',
            'mutator' => $mutator,
            'start' => $start,
            'end' => $end,
            'replacement' => $replacement,
            'minus' => $this->lineText($line),
            'plus' => trim(explode("\n", $plus)[0]),
        ];
    }

    public function enterNode(Node $node)
    {
        if ($node instanceof Node\Stmt\ClassMethod || $node instanceof Node\Stmt\Function_) {
            $this->methods[] = $node->name->toString();
        }
        // 演算子: 左右のあいだの文字列の中の演算子だけを入れ替える（空白はそのまま）
        $cls = get_class($node);
        if (isset(SWAP[$cls])) {
            [$from, $to, $name] = SWAP[$cls];
            $a = $node->left->getEndFilePos() + 1;
            $b = $node->right->getStartFilePos() - 1;
            $mid = substr($this->code, $a, $b - $a + 1);
            $pos = stripos($mid, $from);
            if ($pos !== false) {
                $this->add($node, $name, $a, $b, substr($mid, 0, $pos) . $to . substr($mid, $pos + strlen($from)));
            }
        }
        // 否定を外す: !x → x
        if ($node instanceof Expr\BooleanNot) {
            $this->add($node, 'LogicalNot', $node->getStartFilePos(), $node->getEndFilePos(), $this->text($node->expr));
        }
        // if と elseif の条件を反転する: if (c) → if (!(c))
        if ($node instanceof Node\Stmt\If_ || $node instanceof Node\Stmt\ElseIf_) {
            $c = $node->cond;
            $this->add($c, 'IfNegation', $c->getStartFilePos(), $c->getEndFilePos(), '!(' . $this->text($c) . ')');
        }
        // 三項演算子の条件を反転する
        if ($node instanceof Expr\Ternary && $node->if !== null) {
            $c = $node->cond;
            $this->add($c, 'TernaryNegation', $c->getStartFilePos(), $c->getEndFilePos(), '!(' . $this->text($c) . ')');
        }
        // true と false を入れ替える
        if ($node instanceof Expr\ConstFetch) {
            $n = strtolower($node->name->toString());
            if ($n === 'true' || $n === 'false') {
                $this->add($node, $n === 'true' ? 'TrueValue' : 'FalseValue', $node->getStartFilePos(), $node->getEndFilePos(), $n === 'true' ? 'false' : 'true');
            }
        }
        // 整数: n → n+1（0 → 1、1 → 0）
        if ($node instanceof Node\Scalar\Int_) {
            $v = $node->value;
            $this->add($node, 'IncrementInteger', $node->getStartFilePos(), $node->getEndFilePos(), (string) ($v === 1 ? 0 : $v + 1));
        }
        // 呼び出しだけの文を消す: $this->x->y(...); → ;
        if ($node instanceof Node\Stmt\Expression
            && ($node->expr instanceof Expr\MethodCall || $node->expr instanceof Expr\StaticCall || $node->expr instanceof Expr\FuncCall)) {
            $this->add($node, 'MethodCallRemoval', $node->getStartFilePos(), $node->getEndFilePos(), ';');
        }
        // return の値を消す: return x; → return null;（値が null か無いものは除く）
        if ($node instanceof Node\Stmt\Return_ && $node->expr !== null
            && !($node->expr instanceof Expr\ConstFetch && strtolower($node->expr->name->toString()) === 'null')) {
            $this->add($node, 'ReturnNull', $node->expr->getStartFilePos(), $node->expr->getEndFilePos(), 'null');
        }
        return null;
    }

    public function leaveNode(Node $node)
    {
        if ($node instanceof Node\Stmt\ClassMethod || $node instanceof Node\Stmt\Function_) {
            array_pop($this->methods);
        }
        return null;
    }
}

$input = json_decode(stream_get_contents(STDIN), true);
if (!is_array($input)) {
    fwrite(STDERR, "入力の JSON が読めない\n");
    exit(2);
}
$parser = (new ParserFactory())->createForHostVersion();
$all = [];
foreach ($input as $item) {
    $path = rtrim($app, '/') . '/' . $item['file'];
    $code = @file_get_contents($path);
    if ($code === false) {
        fwrite(STDERR, "読めない: {$item['file']}\n");
        continue;
    }
    try {
        $ast = $parser->parse($code);
    } catch (PhpParser\Error $e) {
        fwrite(STDERR, "構文解析に失敗: {$item['file']}: {$e->getMessage()}\n");
        continue;
    }
    $v = new Mutants($item['file'], $code, $item['ranges']);
    $t = new NodeTraverser();
    $t->addVisitor($v);
    $t->traverse($ast);
    array_push($all, ...$v->out);
}
echo json_encode($all, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
