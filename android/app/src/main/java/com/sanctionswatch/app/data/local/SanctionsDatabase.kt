package com.sanctionswatch.app.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.TypeConverters
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

@Database(entities = [ArticleEntity::class], version = 2, exportSchema = true)
@TypeConverters(ArticleConverters::class)
abstract class SanctionsDatabase : RoomDatabase() {
    abstract fun articles(): ArticleDao

    companion object {
        val MIGRATION_1_2 = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE articles ADD COLUMN aiTitleZh TEXT NOT NULL DEFAULT ''")
                db.execSQL("ALTER TABLE articles ADD COLUMN aiTranslationZh TEXT NOT NULL DEFAULT ''")
            }
        }

        fun create(context: Context): SanctionsDatabase =
            Room.databaseBuilder(context.applicationContext, SanctionsDatabase::class.java, "sanctions.db")
                .addMigrations(MIGRATION_1_2)
                .build()
    }
}
