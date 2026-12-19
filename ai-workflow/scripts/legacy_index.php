<?php
// 現行（CI3）のコードの関数とメソッドの索引を作る。scripts/scan_legacy.py が呼ぶ部品。
// 使い方: php scripts/legacy_index.php <vendor/autoload.php> <legacy/application>  → 標準出力に JSON
// 構文解析は nikic/php-parser（target の composer.lock にある v5。target/vendor を借りる）。
// ここでは呼び出しを集めるだけで、どのクラスの何に当たるかの解決は scan_legacy.py がする。

[$_, $autoload, $app] = $argv + [null, null, null];
if (!$autoload || !$app || !is_file($autoload) || !is_dir($app)) {
    fwrite(STDERR, "使い方: php legacy_index.php <vendor/autoload.php> <legacy/application>\n");
    exit(2);
}
require $autoload;

use PhpParser\Node;
use PhpParser\Node\Expr;
use PhpParser\NodeTraverser;
use PhpParser\NodeVisitorAbstract;
use PhpParser\ParserFactory;

// 移植の対象になりうるディレクトリ（system/ は CodeIgniter 本体なので見ない）
const DIRS = ['controllers', 'models', 'libraries', 'helpers', 'core', 'hooks'];
// 文字列の第1引数を覚えておく呼び出し（どのテーブル、どのビュー、何を読み込むか）
const DB_TABLE_METHODS = ['from', 'get', 'get_where', 'insert', 'insert_batch', 'update', 'update_batch', 'delete', 'join', 'replace', 'count_all', 'truncate', 'empty_table'];
// CodeIgniter のクエリビルダーのメソッド（続けて呼ぶ形の途中にあれば、その続きもクエリビルダー）
const QB_METHODS = ['select', 'from', 'where', 'or_where', 'where_in', 'or_where_in', 'where_not_in', 'join', 'like', 'or_like',
    'not_like', 'order_by', 'group_by', 'having', 'limit', 'offset', 'group_start', 'or_group_start', 'group_end', 'distinct',
    'get', 'get_where', 'select_max', 'select_min', 'select_sum', 'select_count'];
const LOAD_METHODS = ['model', 'library', 'helper', 'view', 'config', 'language'];

function str_arg(array $args): ?string
{
    if (!$args || !($args[0] instanceof Node\Arg)) {
        return null;
    }
    $v = $args[0]->value;
    return $v instanceof Node\Scalar\String_ ? $v->value : null;
}

/** PHP の組み込みのクラス（DateTime など）にその名前のメソッドがあるか。あれば受け手の分からない呼び出しを推定で辿らない */
function builtin_method(string $m): bool
{
    static $names = null;
    if ($names === null) {
        $names = [];
        foreach (get_declared_classes() as $cls) {
            $r = new ReflectionClass($cls);
            if ($r->isInternal()) {
                foreach ($r->getMethods() as $meth) {
                    $names[strtolower($meth->getName())] = true;
                }
            }
        }
    }
    return isset($names[strtolower($m)]);
}

final class Collector extends NodeVisitorAbstract
{
    public array $symbols = [];
    public array $classes = [];
    private ?array $class = null;
    /** 関数の入れ子（クロージャの中の呼び出しも外側の関数のものとして数える） */
    private array $stack = [];

    public function __construct(private string $file)
    {
    }

    public function enterNode(Node $node)
    {
        if ($node instanceof Node\Stmt\Class_ && $node->name) {
            $methods = array_filter($node->stmts, fn ($s) => $s instanceof Node\Stmt\ClassMethod);
            $first = $methods ? min(array_map(fn ($m) => $m->getDocComment()?->getStartLine() ?? $m->getStartLine(), $methods)) : $node->getEndLine();
            $this->class = [
                'name' => $node->name->toString(),
                'extends' => $node->extends?->toString(),
                'file' => $this->file,
                'start' => $node->getStartLine(),
                'end' => $node->getEndLine(),
                // クラスの頭（プロパティ、定数）。メソッドが $this->casts などを読むので、メソッドを読むなら要る
                'head_end' => max($node->getStartLine(), $first - 1),
            ];
            $this->classes[] = $this->class;
        } elseif ($node instanceof Node\Stmt\ClassMethod && $this->class) {
            $this->push($this->class['name'] . '::' . $node->name->toString(), $node, [
                'kind' => 'method',
                'class' => $this->class['name'],
                'name' => $node->name->toString(),
                'public' => $node->isPublic(),
                'static' => $node->isStatic(),
            ]);
        } elseif ($node instanceof Node\Stmt\Function_ && !$this->stack) {
            $this->push($node->name->toString(), $node, ['kind' => 'function', 'name' => $node->name->toString()]);
        } elseif ($this->stack) {
            $this->call($node);
        }
        return null;
    }

    public function leaveNode(Node $node)
    {
        if ($node instanceof Node\Stmt\Class_ && $node->name) {
            $this->class = null;
        } elseif (($node instanceof Node\Stmt\ClassMethod || $node instanceof Node\Stmt\Function_) && $this->stack
            && end($this->stack)['node'] === $node) {
            $top = array_pop($this->stack);
            unset($top['node']);
            $this->symbols[] = $top;
        }
        return null;
    }

    private function push(string $id, Node $node, array $info): void
    {
        $doc = $node->getDocComment();
        $this->stack[] = $info + [
            'id' => $id,
            'file' => $this->file,
            'start' => $node->getStartLine(),
            'end' => $node->getEndLine(),
            'doc_start' => $doc ? $doc->getStartLine() : $node->getStartLine(),
            'calls' => [],
            'node' => $node,
        ];
    }

    private function add(array $call): void
    {
        $this->stack[count($this->stack) - 1]['calls'][] = $call;
    }

    private function call(Node $node): void
    {
        $line = $node->getStartLine();
        if ($node instanceof Expr\MethodCall || $node instanceof Expr\NullsafeMethodCall) {
            if (!$node->name instanceof Node\Identifier) {
                $this->add(['t' => 'dynamic', 'what' => 'メソッド名が変数', 'line' => $line]);
                return;
            }
            $m = $node->name->toString();
            $var = $node->var;
            // 続けて呼ぶ形（$this->db->where(...)->get('t')）は、先頭が $this->db なら db の呼び出しとして扱う。
            // ほかの先頭（$this->query()->where() など）は前の呼び出しの戻り値で、型が分からない。
            // 前の呼び出しそのものは、木をたどるときに別に数える。
            // 途中にクエリビルダーのメソッド（where など）があれば、続きもクエリビルダー（モデルの query() が返すもの）。
            $chained = false;
            $qb = false;
            while ($var instanceof Expr\MethodCall || $var instanceof Expr\NullsafeMethodCall) {
                if ($var->name instanceof Node\Identifier && in_array(strtolower($var->name->toString()), QB_METHODS, true)) {
                    $qb = true;
                }
                $var = $var->var;
                $chained = true;
            }
            if ($chained && !($var instanceof Expr\PropertyFetch && $var->name instanceof Node\Identifier && $var->name->toString() === 'db')) {
                $this->add($qb
                    ? ['t' => 'prop', 'p' => 'db', 'm' => $m, 'line' => $line]
                    : ['t' => 'unknown', 'm' => $m, 'line' => $line] + (builtin_method($m) ? ['builtin' => true] : []));
                return;
            }
            if ($var instanceof Expr\Variable && $var->name === 'this') {
                $this->add(['t' => 'this', 'm' => $m, 'line' => $line]);
            } elseif ($var instanceof Expr\PropertyFetch && $var->name instanceof Node\Identifier) {
                // $this->X->m()、$this->CI->X->m()、$CI->X->m() はどれも「X という読み込み済みの部品の m」
                $x = $var->name->toString();
                $c = ['t' => 'prop', 'p' => $x, 'm' => $m, 'line' => $line] + (builtin_method($m) ? ['builtin' => true] : []);
                $s = str_arg($node->args);
                if ($x === 'load' && in_array($m, LOAD_METHODS, true)) {
                    $c = ['t' => 'load', 'what' => $m, 'arg' => $s, 'line' => $line];
                } elseif ($x === 'api' && $m === 'model') {
                    $c = ['t' => 'load', 'what' => 'model', 'arg' => $s, 'line' => $line];
                } elseif ($x === 'db' && $s !== null && in_array($m, DB_TABLE_METHODS, true)) {
                    $c['table'] = $s;
                }
                $this->add($c);
            } elseif ($var instanceof Expr\PropertyFetch) {
                $this->add(['t' => 'dynamic', 'what' => '部品の名前が変数（$this->$x->' . $m . '）', 'line' => $line]);
            } else {
                // 受け手が変数や式（$date->format() など）。型は分からないので名前だけ覚える
                $this->add(['t' => 'unknown', 'm' => $m, 'line' => $line] + (builtin_method($m) ? ['builtin' => true] : []));
            }
        } elseif ($node instanceof Expr\StaticCall) {
            if (!$node->name instanceof Node\Identifier || !$node->class instanceof Node\Name) {
                $this->add(['t' => 'dynamic', 'what' => '静的呼び出しのクラスか名前が変数', 'line' => $line]);
                return;
            }
            $cls = $node->class->toString();
            $m = $node->name->toString();
            $t = match (strtolower($cls)) {
                'parent' => 'parent',
                'self', 'static' => 'this',
                default => 'static',
            };
            $this->add(['t' => $t, 'c' => $cls, 'm' => $m, 'line' => $line]);
        } elseif ($node instanceof Expr\FuncCall) {
            if (!$node->name instanceof Node\Name) {
                $this->add(['t' => 'dynamic', 'what' => '関数名が変数', 'line' => $line]);
                return;
            }
            $f = $node->name->toString();
            $s = str_arg($node->args);
            if (in_array(strtolower($f), ['call_user_func', 'call_user_func_array'], true)) {
                $this->add(['t' => 'dynamic', 'what' => $f . ($s ? "('$s')" : ''), 'line' => $line]);
            }
            // PHP の組み込み関数は呼び出しとして数えない（vendor の autoload が定義する Laravel のヘルパーと区別するため isInternal で見る）
            if (function_exists($f) && (new ReflectionFunction($f))->isInternal()) {
                return;
            }
            $this->add(['t' => 'func', 'f' => $f, 'line' => $line]);
        } elseif ($node instanceof Expr\New_) {
            if ($node->class instanceof Node\Name) {
                $cls = $node->class->toString();
                if (class_exists($cls, false) && (new ReflectionClass($cls))->isInternal()) {
                    return;
                }
                $this->add(['t' => 'new', 'c' => $node->class->toString(), 'line' => $line]);
            } elseif (!$node->class instanceof Node\Stmt\Class_) {
                $this->add(['t' => 'dynamic', 'what' => 'new のクラス名が変数', 'line' => $line]);
            }
        } elseif ($node instanceof Expr\Include_) {
            $this->add(['t' => 'dynamic', 'what' => 'include/require', 'line' => $line]);
        }
    }
}

$parser = (new ParserFactory())->createForNewestSupportedVersion();
$out = ['symbols' => [], 'classes' => [], 'files' => [], 'errors' => []];
$app = rtrim($app, '/');
foreach (DIRS as $dir) {
    if (!is_dir("$app/$dir")) {
        continue;
    }
    $it = new RecursiveIteratorIterator(new RecursiveDirectoryIterator("$app/$dir", FilesystemIterator::SKIP_DOTS));
    $paths = [];
    foreach ($it as $f) {
        if ($f->getExtension() === 'php') {
            $paths[] = $f->getPathname();
        }
    }
    sort($paths);
    foreach ($paths as $path) {
        $rel = substr($path, strlen($app) + 1);
        $code = file_get_contents($path);
        $out['files'][$rel] = substr_count($code, "\n") + 1;
        try {
            $ast = $parser->parse($code);
        } catch (PhpParser\Error $e) {
            $out['errors'][] = "$rel: " . $e->getMessage();
            continue;
        }
        $c = new Collector($rel);
        $t = new NodeTraverser();
        $t->addVisitor($c);
        $t->traverse($ast);
        array_push($out['symbols'], ...$c->symbols);
        array_push($out['classes'], ...$c->classes);
    }
}
// ビューは呼ばれたら丸ごと要るので、行数だけ
if (is_dir("$app/views")) {
    $it = new RecursiveIteratorIterator(new RecursiveDirectoryIterator("$app/views", FilesystemIterator::SKIP_DOTS));
    foreach ($it as $f) {
        if ($f->getExtension() === 'php') {
            $rel = substr($f->getPathname(), strlen($app) + 1);
            $out['files'][$rel] = substr_count(file_get_contents($f->getPathname()), "\n") + 1;
        }
    }
}
echo json_encode($out, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
